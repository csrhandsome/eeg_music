import { Suspense } from "react";
import { P5Canvas } from "@p5-wrapper/react";
import { musicGameSketch } from "../p5/musicGameSketch";

const P5Overlay = () => {
  return (
    <div
      id="p5-canvas-container"
      className="pointer-events-none fixed inset-0 z-1 h-full w-full"
    >
      <Suspense fallback={null}>
        <P5Canvas sketch={musicGameSketch} />
      </Suspense>
    </div>
  );
};

export default P5Overlay;
