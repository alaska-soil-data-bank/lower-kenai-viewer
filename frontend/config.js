// Local page -> local backend; anywhere else -> Cloud Run.
window.VIEWER_CONFIG = {
  API_BASE: ["localhost", "127.0.0.1"].includes(location.hostname)
    ? "http://127.0.0.1:8000"
    : "https://lower-kenai-api-1062400256329.us-central1.run.app"
};
