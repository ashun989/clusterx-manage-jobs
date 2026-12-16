/// <reference types="vite/client" />

interface Window {
  __CLUSTERX_MONITOR_CONFIG__?: {
    apiBaseUrl?: string;
    developer?: { name?: string; feishuOpenId?: string; email?: string };
  };
}
