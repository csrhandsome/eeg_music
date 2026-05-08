import { useEffect, useState } from "react";

const normalize = (hash: string) => (hash && hash.startsWith("#") ? hash : "#/");

export const useHashRoute = () => {
  const [route, setRoute] = useState(() => normalize(window.location.hash));

  useEffect(() => {
    if (!window.location.hash) {
      window.location.hash = "#/";
    }

    const handleChange = () => {
      setRoute(normalize(window.location.hash));
    };

    window.addEventListener("hashchange", handleChange);
    return () => window.removeEventListener("hashchange", handleChange);
  }, []);

  return route;
};
