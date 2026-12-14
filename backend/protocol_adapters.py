"""
Protocol translation layer for the Big Three LLM APIs:
  1. OpenAI (/v1/chat/completions, /v1/completions, /v1/responses, /v1/models)
  2. Anthropic Claude Messages (/v1/messages, /v1/messages/count_tokens)
  3. Google Gemini REST v1beta (/v1beta/models, :generateContent, :streamGenerateContent, :countTokens)

All non-OpenAI protocols translate bidirectionally against llama-server's OpenAI
`/v1/chat/completions` endpoint, supporting streaming SSE, reasoning/thinking blocks,
tool/function calling, multimodal images, and accurate usage metrics extraction.
"""

from __future__ import annotations

import json
import secrets
from typing import Any, AsyncIterator

import httpx


# ============================================================================
# Shared Helpers
# ============================================================================

def _estimate_text_tokens(text: str) -> int:
    if not text:
        return 0
    # Practical cross-language heuristic (~1 token per 3.2 UTF-8 chars for mixed CN/EN)
    return max(1, int(len(text) / 3.2))


def _safe_json_loads(raw: str) -> Any:
    if not raw or not raw.strip():
        return {}
    try:
        return json.loads(raw)
    except Exception:
        return {"raw": raw}


def _extract_think_split(text: str) -> tuple[str, str]:
    """Split inline <think>...</think> tags if a model emits them inside content."""
    if not text or not text.lstrip().startswith("<think>"):
        return "", text
    stripped = text.lstrip()
    end_idx = stripped.find("</think>")
    if end_idx == -1:
        return stripped[len("<think>"):].strip(), ""
    think = stripped[len("<think>"):end_idx].strip()
    rest = stripped[end_idx + len("</think>"):].lstrip()
    return think, rest


def _map_finish_to_anthropic(reason: str | None) -> str:
    r = (reason or "").lower()
    if r in ("length", "max_tokens"):
        return "max_tokens"
    if r in ("tool_calls", "function_call", "tool_use"):
        return "tool_use"
    if r in ("stop_sequence",):
        return "stop_sequence"
    return "end_turn"


def _map_finish_to_gemini(reason: str | None) -> str:
    r = (reason or "").lower()
    if r in ("length", "max_tokens"):
        return "MAX_TOKENS"
    if r in ("content_filter", "safety"):
        return "SAFETY"
    return "STOP"


# ============================================================================
# 1. Anthropic Claude Messages API <-> OpenAI Chat Completions
# ============================================================================

def _anthropic_system_to_text(system_val: Any) -> str:
    if isinstance(system_val, str):
        return system_val
    if isinstance(system_val, list):
        parts: list[str] = []
        for blk in system_val:
            if isinstance(blk, str):
                parts.append(blk)
            elif isinstance(blk, dict) and blk.get("type") == "text":
                parts.append(str(blk.get("text", "")))
        return "\n".join(p for p in parts if p)
    return ""


def _anthropic_tool_result_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        chunks: list[str] = []
        for item in content:
            if isinstance(item, str):
                chunks.append(item)
            elif isinstance(item, dict):
                if item.get("type") == "text":
                    chunks.append(str(item.get("text", "")))
                else:
                    chunks.append(json.dumps(item, ensure_ascii=False))
        return "\n".join(chunks)
    if content is None:
        return ""
    return json.dumps(content, ensure_ascii=False)


def anthropic_to_openai_request(
    payload: dict[str, Any],
    model_alias: str,
    effective_thinking: str = "off",
) -> dict[str, Any]:
    messages: list[dict[str, Any]] = []

    sys_text = _anthropic_system_to_text(payload.get("system"))
    if sys_text:
        messages.append({"role": "system", "content": sys_text})

    for msg in payload.get("messages") or []:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role", "user"))
        content = msg.get("content")

        if isinstance(content, str):
            messages.append({"role": role, "content": content})
            continue

        if not isinstance(content, list):
            messages.append({"role": role, "content": str(content or "")})
            continue

        # Handle structured content blocks (text, image, tool_use, tool_result, thinking)
        text_parts: list[str] = []
        multimodal_parts: list[dict[str, Any]] = []
        has_image = False
        tool_calls: list[dict[str, Any]] = []
        tool_results: list[dict[str, Any]] = []

        for blk in content:
            if isinstance(blk, str):
                text_parts.append(blk)
                multimodal_parts.append({"type": "text", "text": blk})
                continue
            if not isinstance(blk, dict):
                continue
            btype = blk.get("type", "")
            if btype == "text":
                t = str(blk.get("text", ""))
                text_parts.append(t)
                multimodal_parts.append({"type": "text", "text": t})
            elif btype == "image":
                src = blk.get("source") or {}
                if src.get("type") == "base64":
                    media = src.get("media_type", "image/png")
                    data = src.get("data", "")
                    multimodal_parts.append(
                        {"type": "image_url", "image_url": {"url": f"data:{media};base64,{data}"}}
                    )
                    has_image = True
                elif src.get("type") == "url" and src.get("url"):
                    multimodal_parts.append(
                        {"type": "image_url", "image_url": {"url": str(src["url"])}}
                    )
                    has_image = True
            elif btype == "tool_use":
                call_id = str(blk.get("id") or f"call_{secrets.token_hex(6)}")
                name = str(blk.get("name", ""))
                inp = blk.get("input", {})
                args_str = inp if isinstance(inp, str) else json.dumps(inp, ensure_ascii=False)
                tool_calls.append(
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {"name": name, "arguments": args_str},
                    }
                )
            elif btype == "tool_result":
                tool_results.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(blk.get("tool_use_id", "")),
                        "content": _anthropic_tool_result_to_text(blk.get("content")),
                    }
                )
            # thinking / redacted_thinking blocks are omitted from replay history cleanly

        if role == "assistant":
            out_msg: dict[str, Any] = {"role": "assistant"}
            if text_parts:
                out_msg["content"] = "\n".join(text_parts)
            elif not tool_calls:
                out_msg["content"] = ""
            else:
                out_msg["content"] = None
            if tool_calls:
                out_msg["tool_calls"] = tool_calls
            messages.append(out_msg)
        else:
            # Emit tool results first (OpenAI requires tool role immediately after assistant tool_calls)
            for tr in tool_results:
                messages.append(tr)
            if has_image:
                messages.append({"role": role, "content": multimodal_parts})
            elif text_parts or not tool_results:
                messages.append({"role": role, "content": "\n".join(text_parts)})

    stream = bool(payload.get("stream", False))
    oai: dict[str, Any] = {
        "model": model_alias,
        "messages": messages,
        "stream": stream,
    }
    if stream:
        oai["stream_options"] = {"include_usage": True}

    if payload.get("max_tokens") is not None:
        oai["max_tokens"] = int(payload["max_tokens"])
    if payload.get("temperature") is not None:
        oai["temperature"] = float(payload["temperature"])
    if payload.get("top_p") is not None:
        oai["top_p"] = float(payload["top_p"])
    if payload.get("stop_sequences"):
        oai["stop"] = list(payload["stop_sequences"])

    # Tools translation
    if isinstance(payload.get("tools"), list) and payload["tools"]:
        oai_tools = []
        for tool in payload["tools"]:
            if not isinstance(tool, dict) or not tool.get("name"):
                continue
            oai_tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool["name"],
                        "description": tool.get("description", ""),
                        "parameters": tool.get("input_schema") or {"type": "object", "properties": {}},
                    },
                }
            )
        if oai_tools:
            oai["tools"] = oai_tools

    tc = payload.get("tool_choice")
    if isinstance(tc, dict):
        tc_type = tc.get("type", "")
        if tc_type == "auto":
            oai["tool_choice"] = "auto"
        elif tc_type == "any":
            oai["tool_choice"] = "required"
        elif tc_type == "none":
            oai["tool_choice"] = "none"
        elif tc_type == "tool" and tc.get("name"):
            oai["tool_choice"] = {"type": "function", "function": {"name": tc["name"]}}

    # Respect server thinking setting to avoid Jinja template exceptions
    _ = effective_thinking
    return oai


def openai_to_anthropic_response(
    oai_resp: dict[str, Any],
    requested_model: str,
) -> tuple[dict[str, Any], int, int]:
    choices = oai_resp.get("choices") or []
    choice = choices[0] if choices else {}
    msg = choice.get("message") or {}
    finish_reason = choice.get("finish_reason")

    content_blocks: list[dict[str, Any]] = []
    reasoning = str(msg.get("reasoning_content") or "")
    raw_text = str(msg.get("content") or "")

    if not reasoning and raw_text:
        inline_think, raw_text = _extract_think_split(raw_text)
        if inline_think:
            reasoning = inline_think

    if reasoning:
        content_blocks.append({"type": "thinking", "thinking": reasoning})
    if raw_text:
        content_blocks.append({"type": "text", "text": raw_text})

    for tc in msg.get("tool_calls") or []:
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function") or {}
        args_obj = _safe_json_loads(str(fn.get("arguments") or "{}"))
        if not isinstance(args_obj, dict):
            args_obj = {"value": args_obj}
        content_blocks.append(
            {
                "type": "tool_use",
                "id": str(tc.get("id") or f"toolu_{secrets.token_hex(6)}"),
                "name": str(fn.get("name", "")),
                "input": args_obj,
            }
        )

    if not content_blocks:
        content_blocks.append({"type": "text", "text": ""})

    usage = oai_resp.get("usage") or {}
    in_tok = int(usage.get("prompt_tokens") or 0)
    out_tok = int(usage.get("completion_tokens") or 0)

    msg_id = str(oai_resp.get("id") or f"msg_{secrets.token_hex(12)}")
    if not msg_id.startswith("msg_"):
        msg_id = f"msg_{msg_id}"

    stop_reason = _map_finish_to_anthropic(finish_reason)
    if any(b.get("type") == "tool_use" for b in content_blocks) and stop_reason == "end_turn":
        stop_reason = "tool_use"

    body = {
        "id": msg_id,
        "type": "message",
        "role": "assistant",
        "model": requested_model,
        "content": content_blocks,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {
            "input_tokens": in_tok,
            "output_tokens": out_tok,
        },
    }
    return body, in_tok, out_tok


def _sse_anthropic(event: str, data: dict[str, Any]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")


async def stream_openai_to_anthropic(
    upstream_resp: httpx.Response,
    requested_model: str,
    usage_out: dict[str, int],
) -> AsyncIterator[bytes]:
    msg_id = f"msg_{secrets.token_hex(12)}"
    yield _sse_anthropic(
        "message_start",
        {
            "type": "message_start",
            "message": {
                "id": msg_id,
                "type": "message",
                "role": "assistant",
                "model": requested_model,
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 0, "output_tokens": 0},
            },
        },
    )

    block_idx = -1
    active_block_type: str | None = None  # "thinking" | "text" | "tool_use"
    tool_index_map: dict[int, int] = {}  # openai tool_call index -> anthropic content block index
    finish_reason: str | None = None
    has_tool_use = False
    in_tok = 0
    out_tok = 0

    def _close_active_block() -> list[bytes]:
        nonlocal active_block_type
        if active_block_type is not None and block_idx >= 0:
            active_block_type = None
            return [_sse_anthropic("content_block_stop", {"type": "content_block_stop", "index": block_idx})]
        return []

    buffer = ""
    try:
        async for raw_chunk in upstream_resp.aiter_text():
            buffer += raw_chunk
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                ln = line.strip()
                if not ln.startswith("data:"):
                    continue
                payload_str = ln[5:].strip()
                if not payload_str or payload_str == "[DONE]":
                    continue
                try:
                    chunk = json.loads(payload_str)
                except Exception:
                    continue

                if isinstance(chunk.get("usage"), dict):
                    u = chunk["usage"]
                    in_tok = int(u.get("prompt_tokens") or in_tok)
                    out_tok = int(u.get("completion_tokens") or out_tok)

                choices = chunk.get("choices") or []
                if not choices:
                    continue
                c0 = choices[0]
                if c0.get("finish_reason"):
                    finish_reason = str(c0["finish_reason"])
                delta = c0.get("delta") or {}

                # 1. Thinking delta
                reasoning = delta.get("reasoning_content")
                if reasoning:
                    if active_block_type != "thinking":
                        for ev in _close_active_block():
                            yield ev
                        block_idx += 1
                        active_block_type = "thinking"
                        yield _sse_anthropic(
                            "content_block_start",
                            {
                                "type": "content_block_start",
                                "index": block_idx,
                                "content_block": {"type": "thinking", "thinking": ""},
                            },
                        )
                    yield _sse_anthropic(
                        "content_block_delta",
                        {
                            "type": "content_block_delta",
                            "index": block_idx,
                            "delta": {"type": "thinking_delta", "thinking": str(reasoning)},
                        },
                    )

                # 2. Text delta
                content_delta = delta.get("content")
                if content_delta:
                    if active_block_type != "text":
                        for ev in _close_active_block():
                            yield ev
                        block_idx += 1
                        active_block_type = "text"
                        yield _sse_anthropic(
                            "content_block_start",
                            {
                                "type": "content_block_start",
                                "index": block_idx,
                                "content_block": {"type": "text", "text": ""},
                            },
                        )
                    yield _sse_anthropic(
                        "content_block_delta",
                        {
                            "type": "content_block_delta",
                            "index": block_idx,
                            "delta": {"type": "text_delta", "text": str(content_delta)},
                        },
                    )

                # 3. Tool call deltas
                for tc in delta.get("tool_calls") or []:
                    if not isinstance(tc, dict):
                        continue
                    has_tool_use = True
                    oai_tc_idx = int(tc.get("index", 0))
                    fn = tc.get("function") or {}
                    if oai_tc_idx not in tool_index_map:
                        for ev in _close_active_block():
                            yield ev
                        block_idx += 1
                        active_block_type = "tool_use"
                        tool_index_map[oai_tc_idx] = block_idx
                        yield _sse_anthropic(
                            "content_block_start",
                            {
                                "type": "content_block_start",
                                "index": block_idx,
                                "content_block": {
                                    "type": "tool_use",
                                    "id": str(tc.get("id") or f"toolu_{secrets.token_hex(6)}"),
                                    "name": str(fn.get("name") or ""),
                                    "input": {},
                                },
                            },
                        )
                    arg_delta = fn.get("arguments")
                    if arg_delta:
                        yield _sse_anthropic(
                            "content_block_delta",
                            {
                                "type": "content_block_delta",
                                "index": tool_index_map[oai_tc_idx],
                                "delta": {"type": "input_json_delta", "partial_json": str(arg_delta)},
                            },
                        )
    finally:
        await upstream_resp.aclose()

    for ev in _close_active_block():
        yield ev

    stop_reason = _map_finish_to_anthropic(finish_reason)
    if has_tool_use and stop_reason == "end_turn":
        stop_reason = "tool_use"

    usage_out["prompt_tokens"] = in_tok
    usage_out["completion_tokens"] = out_tok
    usage_out["total_tokens"] = in_tok + out_tok

    yield _sse_anthropic(
        "message_delta",
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": out_tok},
        },
    )
    yield _sse_anthropic("message_stop", {"type": "message_stop"})


def estimate_anthropic_tokens(payload: dict[str, Any]) -> int:
    total = _estimate_text_tokens(_anthropic_system_to_text(payload.get("system")))
    for msg in payload.get("messages") or []:
        if isinstance(msg, dict):
            total += _estimate_text_tokens(_anthropic_tool_result_to_text(msg.get("content")))
    if payload.get("tools"):
        total += _estimate_text_tokens(json.dumps(payload["tools"], ensure_ascii=False))
    return max(1, total)


# ============================================================================
# 2. Google Gemini REST v1beta API <-> OpenAI Chat Completions
# ============================================================================

def _gemini_parts_to_text(parts: Any) -> str:
    if isinstance(parts, str):
        return parts
    if not isinstance(parts, list):
        return ""
    texts: list[str] = []
    for p in parts:
        if isinstance(p, dict) and p.get("text") is not None:
            texts.append(str(p["text"]))
        elif isinstance(p, str):
            texts.append(p)
    return "\n".join(texts)


def gemini_to_openai_request(
    payload: dict[str, Any],
    model_alias: str,
    stream: bool = False,
    effective_thinking: str = "off",
) -> dict[str, Any]:
    messages: list[dict[str, Any]] = []

    sys_inst = payload.get("systemInstruction") or payload.get("system_instruction")
    if isinstance(sys_inst, dict):
        sys_txt = _gemini_parts_to_text(sys_inst.get("parts"))
        if sys_txt:
            messages.append({"role": "system", "content": sys_txt})
    elif isinstance(sys_inst, str) and sys_inst.strip():
        messages.append({"role": "system", "content": sys_inst})

    for item in payload.get("contents") or []:
        if not isinstance(item, dict):
            continue
        raw_role = str(item.get("role", "user")).lower()
        role = "assistant" if raw_role == "model" else "user"
        parts = item.get("parts") or []

        text_parts: list[str] = []
        multimodal_parts: list[dict[str, Any]] = []
        has_image = False
        tool_calls: list[dict[str, Any]] = []
        tool_results: list[dict[str, Any]] = []

        for p in parts:
            if isinstance(p, str):
                text_parts.append(p)
                multimodal_parts.append({"type": "text", "text": p})
                continue
            if not isinstance(p, dict):
                continue
            if p.get("thought") is True:
                continue
            if "text" in p and p["text"] is not None:
                t = str(p["text"])
                text_parts.append(t)
                multimodal_parts.append({"type": "text", "text": t})
            inline = p.get("inlineData") or p.get("inline_data")
            if isinstance(inline, dict) and inline.get("data"):
                mime = inline.get("mimeType") or inline.get("mime_type") or "image/png"
                multimodal_parts.append(
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{inline['data']}"}}
                )
                has_image = True
            fcall = p.get("functionCall") or p.get("function_call")
            if isinstance(fcall, dict) and fcall.get("name"):
                call_id = str(fcall.get("id") or f"call_{secrets.token_hex(6)}")
                args = fcall.get("args") or {}
                tool_calls.append(
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": str(fcall["name"]),
                            "arguments": json.dumps(args, ensure_ascii=False),
                        },
                    }
                )
            fresp = p.get("functionResponse") or p.get("function_response")
            if isinstance(fresp, dict) and fresp.get("name"):
                resp_body = fresp.get("response", {})
                tool_results.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(fresp.get("id") or fresp["name"]),
                        "name": str(fresp["name"]),
                        "content": json.dumps(resp_body, ensure_ascii=False)
                        if not isinstance(resp_body, str)
                        else resp_body,
                    }
                )

        if role == "assistant":
            out_msg: dict[str, Any] = {"role": "assistant"}
            if text_parts:
                out_msg["content"] = "\n".join(text_parts)
            elif not tool_calls:
                out_msg["content"] = ""
            else:
                out_msg["content"] = None
            if tool_calls:
                out_msg["tool_calls"] = tool_calls
            messages.append(out_msg)
        else:
            for tr in tool_results:
                messages.append(tr)
            if has_image:
                messages.append({"role": "user", "content": multimodal_parts})
            elif text_parts or not tool_results:
                messages.append({"role": "user", "content": "\n".join(text_parts)})

    oai: dict[str, Any] = {
        "model": model_alias,
        "messages": messages,
        "stream": stream,
    }
    if stream:
        oai["stream_options"] = {"include_usage": True}

    gen = payload.get("generationConfig") or payload.get("generation_config") or {}
    if isinstance(gen, dict):
        max_out = gen.get("maxOutputTokens") or gen.get("max_output_tokens")
        if max_out is not None:
            oai["max_tokens"] = int(max_out)
        if gen.get("temperature") is not None:
            oai["temperature"] = float(gen["temperature"])
        top_p = gen.get("topP") if gen.get("topP") is not None else gen.get("top_p")
        if top_p is not None:
            oai["top_p"] = float(top_p)
        stops = gen.get("stopSequences") or gen.get("stop_sequences")
        if stops:
            oai["stop"] = list(stops)
        resp_mime = gen.get("responseMimeType") or gen.get("response_mime_type")
        if resp_mime == "application/json":
            oai["response_format"] = {"type": "json_object"}

    # Tools translation
    oai_tools = []
    for tool_grp in payload.get("tools") or []:
        if not isinstance(tool_grp, dict):
            continue
        decls = tool_grp.get("functionDeclarations") or tool_grp.get("function_declarations") or []
        for fn in decls:
            if not isinstance(fn, dict) or not fn.get("name"):
                continue
            oai_tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": fn["name"],
                        "description": fn.get("description", ""),
                        "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
                    },
                }
            )
    if oai_tools:
        oai["tools"] = oai_tools

    tcfg = payload.get("toolConfig") or payload.get("tool_config") or {}
    fcfg = tcfg.get("functionCallingConfig") or tcfg.get("function_calling_config") or {}
    mode = str(fcfg.get("mode") or "").upper()
    if mode == "AUTO":
        oai["tool_choice"] = "auto"
    elif mode == "ANY":
        oai["tool_choice"] = "required"
    elif mode == "NONE":
        oai["tool_choice"] = "none"

    _ = effective_thinking
    return oai


def openai_to_gemini_response(
    oai_resp: dict[str, Any],
    model_name: str,
) -> tuple[dict[str, Any], int, int]:
    choices = oai_resp.get("choices") or []
    choice = choices[0] if choices else {}
    msg = choice.get("message") or {}
    finish_reason = _map_finish_to_gemini(choice.get("finish_reason"))

    parts: list[dict[str, Any]] = []
    reasoning = str(msg.get("reasoning_content") or "")
    raw_text = str(msg.get("content") or "")

    if not reasoning and raw_text:
        inline_think, raw_text = _extract_think_split(raw_text)
        if inline_think:
            reasoning = inline_think

    if reasoning:
        parts.append({"text": reasoning, "thought": True})
    if raw_text:
        parts.append({"text": raw_text})

    for tc in msg.get("tool_calls") or []:
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function") or {}
        args_obj = _safe_json_loads(str(fn.get("arguments") or "{}"))
        if not isinstance(args_obj, dict):
            args_obj = {"value": args_obj}
        parts.append(
            {
                "functionCall": {
                    "name": str(fn.get("name", "")),
                    "args": args_obj,
                }
            }
        )

    if not parts:
        parts.append({"text": ""})

    usage = oai_resp.get("usage") or {}
    in_tok = int(usage.get("prompt_tokens") or 0)
    out_tok = int(usage.get("completion_tokens") or 0)
    tot_tok = int(usage.get("total_tokens") or (in_tok + out_tok))

    body = {
        "candidates": [
            {
                "content": {"role": "model", "parts": parts},
                "finishReason": finish_reason,
                "index": 0,
            }
        ],
        "usageMetadata": {
            "promptTokenCount": in_tok,
            "candidatesTokenCount": out_tok,
            "totalTokenCount": tot_tok,
        },
        "modelVersion": model_name,
    }
    return body, in_tok, out_tok


async def stream_openai_to_gemini(
    upstream_resp: httpx.Response,
    model_name: str,
    alt_sse: bool,
    usage_out: dict[str, int],
) -> AsyncIterator[bytes]:
    in_tok = 0
    out_tok = 0
    finish_reason: str | None = None
    pending_tools: dict[int, dict[str, str]] = {}
    emitted_any = False

    def _encode_chunk(obj: dict[str, Any]) -> bytes:
        nonlocal emitted_any
        raw = json.dumps(obj, ensure_ascii=False)
        if alt_sse:
            emitted_any = True
            return f"data: {raw}\n\n".encode("utf-8")
        prefix = ",\n" if emitted_any else "["
        emitted_any = True
        return f"{prefix}{raw}".encode("utf-8")

    buffer = ""
    try:
        async for raw_chunk in upstream_resp.aiter_text():
            buffer += raw_chunk
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                ln = line.strip()
                if not ln.startswith("data:"):
                    continue
                payload_str = ln[5:].strip()
                if not payload_str or payload_str == "[DONE]":
                    continue
                try:
                    chunk = json.loads(payload_str)
                except Exception:
                    continue

                if isinstance(chunk.get("usage"), dict):
                    u = chunk["usage"]
                    in_tok = int(u.get("prompt_tokens") or in_tok)
                    out_tok = int(u.get("completion_tokens") or out_tok)

                choices = chunk.get("choices") or []
                if not choices:
                    continue
                c0 = choices[0]
                if c0.get("finish_reason"):
                    finish_reason = str(c0["finish_reason"])
                delta = c0.get("delta") or {}

                parts: list[dict[str, Any]] = []
                if delta.get("reasoning_content"):
                    parts.append({"text": str(delta["reasoning_content"]), "thought": True})
                if delta.get("content"):
                    parts.append({"text": str(delta["content"])})

                for tc in delta.get("tool_calls") or []:
                    if not isinstance(tc, dict):
                        continue
                    idx = int(tc.get("index", 0))
                    fn = tc.get("function") or {}
                    slot = pending_tools.setdefault(idx, {"name": "", "arguments": ""})
                    if fn.get("name"):
                        slot["name"] = str(fn["name"])
                    if fn.get("arguments"):
                        slot["arguments"] += str(fn["arguments"])

                if parts:
                    yield _encode_chunk(
                        {
                            "candidates": [
                                {
                                    "content": {"role": "model", "parts": parts},
                                    "index": 0,
                                }
                            ],
                            "modelVersion": model_name,
                        }
                    )
    finally:
        await upstream_resp.aclose()

    # Flush buffered tool calls + final finishReason & usageMetadata
    final_parts: list[dict[str, Any]] = []
    for idx in sorted(pending_tools.keys()):
        slot = pending_tools[idx]
        args_obj = _safe_json_loads(slot["arguments"])
        if not isinstance(args_obj, dict):
            args_obj = {"value": args_obj}
        final_parts.append({"functionCall": {"name": slot["name"], "args": args_obj}})

    usage_out["prompt_tokens"] = in_tok
    usage_out["completion_tokens"] = out_tok
    usage_out["total_tokens"] = in_tok + out_tok

    final_candidate: dict[str, Any] = {
        "content": {"role": "model", "parts": final_parts or [{"text": ""}]},
        "finishReason": _map_finish_to_gemini(finish_reason),
        "index": 0,
    }
    yield _encode_chunk(
        {
            "candidates": [final_candidate],
            "usageMetadata": {
                "promptTokenCount": in_tok,
                "candidatesTokenCount": out_tok,
                "totalTokenCount": in_tok + out_tok,
            },
            "modelVersion": model_name,
        }
    )

    if not alt_sse:
        yield b"]"


def estimate_gemini_tokens(payload: dict[str, Any]) -> int:
    total = 0
    sys_inst = payload.get("systemInstruction") or payload.get("system_instruction")
    if isinstance(sys_inst, dict):
        total += _estimate_text_tokens(_gemini_parts_to_text(sys_inst.get("parts")))
    for c in payload.get("contents") or []:
        if isinstance(c, dict):
            total += _estimate_text_tokens(_gemini_parts_to_text(c.get("parts")))
    return max(1, total)


def build_gemini_model_entry(alias: str, display_name: str, ctx_size: Any) -> dict[str, Any]:
    try:
        ctx_int = int(ctx_size)
    except Exception:
        ctx_int = 65536
    return {
        "name": f"models/{alias}",
        "baseModelId": alias,
        "version": "1.0",
        "displayName": display_name or alias,
        "description": f"Colab GPU hosted GGUF model ({alias})",
        "inputTokenLimit": ctx_int,
        "outputTokenLimit": min(32768, max(4096, ctx_int // 2)),
        "supportedGenerationMethods": [
            "generateContent",
            "streamGenerateContent",
            "countTokens",
        ],
    }
