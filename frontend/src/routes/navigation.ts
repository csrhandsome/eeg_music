export const navigate = (path: string) => {
  if (!path) {
    window.location.hash = "#/";
    return;
  }

  if (path.startsWith("#")) {
    window.location.hash = path;
    return;
  }

  const normalized = path.startsWith("/") ? `#${path}` : `#/${path}`;
  window.location.hash = normalized;
};
