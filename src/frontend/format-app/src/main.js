import { createApp } from 'vue';
import App from './App.vue';
import './style.css';
import './bridge.js';

const mount = document.getElementById('formatApp');
if (mount) {
  createApp(App).mount(mount);
  mount.setAttribute('aria-busy', 'false');
}
