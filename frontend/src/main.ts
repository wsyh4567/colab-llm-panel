import { createApp } from 'vue'
import naive from 'naive-ui'
import 'highlight.js/styles/github-dark.css'
import './style.css'
import App from './App.vue'
import { router } from './router'

createApp(App).use(naive).use(router).mount('#app')
