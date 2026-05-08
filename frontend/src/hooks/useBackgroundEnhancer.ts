import { useEffect } from "react";
import { BackgroundEnhancer } from "../logic/BackgroundEnhancer";

export const useBackgroundEnhancer = () => {
  useEffect(() => {
    const enhancer = new BackgroundEnhancer();
    window.backgroundEnhancer = enhancer;
    return () => {
      enhancer.destroy();
      if (window.backgroundEnhancer === enhancer) {
        delete window.backgroundEnhancer;
      }
    };
  }, []);
};
