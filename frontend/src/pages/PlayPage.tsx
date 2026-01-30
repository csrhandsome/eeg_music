import { useCallback } from "react";
import P5Overlay from "../components/P5Overlay";
import { navigate } from "../routes/navigation";
import GlassSurface from "../components/GlassSurface";

const PlayPage = () => {
  const goToIndex = useCallback(() => navigate("/"), []);
  const goToRecord = useCallback(() => navigate("/record"), []);
  const goToAiGenerate = useCallback(() => navigate("/ai"), []);
  const goToPlay = useCallback(() => navigate("/play"), []);
  const goToHistory = useCallback(() => navigate("/history"), []);

  return (
    <>
      <P5Overlay />

      <button
        onClick={goToIndex}
        title="返回主页"
        className="fixed left-5 top-5 z-[1000] bg-transparent p-0 transition-transform hover:scale-105"
      >
        <img src="/assets/back.svg" alt="返回" className="h-8 w-8" />
      </button>

      <button
        onClick={goToRecord}
        title="录制"
        className="fixed right-5 top-5 z-[1000] bg-transparent p-0 transition-transform hover:scale-105"
      >
        <img src="/assets/record.svg" alt="录制" className="h-8 w-8" />
      </button>

      <button
        onClick={goToAiGenerate}
        title="AI生成"
        className="fixed right-[90px] top-5 z-[1000] bg-transparent p-0 transition-transform hover:scale-105"
      >
        <img
          src="/assets/deepseek_black.png"
          alt="AI生成"
          className="h-8.25 w-8.25"
        />
      </button>

      <div className="fixed bottom-2.5 left-1/2 z-[800] flex -translate-x-1/2 items-center gap-3 max-[480px]:gap-2">
        <div className="relative h-[50px] w-[170px] max-[480px]:h-[45px] max-[480px]:w-[150px]">
          <GlassSurface
            className="rounded-xl text-sm font-medium text-[#1e1e1e]"
            cornerRadius={8}
            onClick={goToPlay}
            padding="0px"
            style={{ position: "absolute", top: "50%", left: "50%" }}
          >
            <div className="flex h-[50px] w-[170px] items-center justify-center gap-2 max-[480px]:h-[45px] max-[480px]:w-[150px] max-[480px]:text-xs">
              <img
                src="/assets/music.svg"
                alt="音乐"
                className="h-4 w-4 max-[480px]:h-3 max-[480px]:w-3"
              />
              <span>心音演奏</span>
            </div>
          </GlassSurface>
        </div>

        <div className="relative h-[50px] w-[170px] max-[480px]:h-[45px] max-[480px]:w-[150px]">
          <GlassSurface
            className="rounded-xl text-sm font-medium text-[#1e1e1e]"
            cornerRadius={8}
            onClick={goToHistory}
            padding="0px"
            style={{ position: "absolute", top: "50%", left: "50%" }}
          >
            <div className="flex h-[50px] w-[170px] items-center justify-center gap-2 max-[480px]:h-[45px] max-[480px]:w-[150px] max-[480px]:text-xs">
              <img
                src="/assets/history.svg"
                alt="心音轨迹"
                className="h-4 w-4 max-[480px]:h-3 max-[480px]:w-3"
              />
              <span>心音轨迹</span>
            </div>
          </GlassSurface>
        </div>
      </div>
    </>
  );
};

export default PlayPage;
