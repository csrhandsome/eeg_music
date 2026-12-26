import { useCallback, useState } from "react";
import { navigate } from "../routes/navigation";
import GlassSurface from "../components/GlassSurface";

const WelcomePage = () => {
  const [loading, setLoading] = useState(false);

  const startMainProgram = useCallback(async () => {
    setLoading(true);
    const protocol = window.location.protocol === "https:" ? "https:" : "http:";
    const hostname = window.location.hostname;
    const serverUrl = `${protocol}//${hostname}:5500/run_script`;

    try {
      await fetch(serverUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ script: "scripts/simple_play.sh" }),
      });
    } catch (error) {
      console.error("脚本执行失败:", error);
    } finally {
      navigate("/play");
    }
  }, []);

  const goToReplay = useCallback(() => {
    navigate("/history");
  }, []);

  return (
    <div className="fixed left-1/2 top-1/2 z-10 flex -translate-x-1/2 -translate-y-1/2 flex-col items-center text-center">
      <div className="flex flex-col items-center gap-[30px]">
        <a href="#/hybrid" className="rounded-full bg-slate-900 px-8 py-3 text-lg font-medium text-white">实时 AI 伴奏试听</a>
        <div className="relative h-20 w-80 max-md:h-18 max-md:w-70 max-[480px]:h-16 max-[480px]:w-60">
          <GlassSurface
            className="cursor-pointer rounded-lg text-2xl font-semibold text-[#1e1e1e]"
            cornerRadius={10}
            onClick={startMainProgram}
            padding="0px"
            style={{ position: "absolute", top: "50%", left: "50%" }}
          >
            <div className="flex h-20 w-80 items-center justify-center gap-2.5 max-md:h-18 max-md:w-70 max-[480px]:h-16 max-[480px]:w-60">
              <img
                src="/assets/music.svg"
                alt="音乐"
                className="h-8.75 w-8.75"
              />
              心音演奏
            </div>
          </GlassSurface>
        </div>

        <div className="relative h-20 w-80 max-md:h-18 max-md:w-70 max-[480px]:h-16 max-[480px]:w-60">
          <GlassSurface
            className="cursor-pointer rounded-lg text-2xl font-semibold text-[#1e1e1e]"
            cornerRadius={10}
            onClick={goToReplay}
            padding="0px"
            style={{ position: "absolute", top: "50%", left: "50%" }}
          >
            <div className="flex h-20 w-80 items-center justify-center gap-2.5 max-md:h-18 max-md:w-70 max-[480px]:h-16 max-[480px]:w-60">
              <img
                src="/assets/history.svg"
                alt="心音轨迹"
                className="h-8.75 w-8.75"
              />
              心音轨迹
            </div>
          </GlassSurface>
        </div>
      </div>

      <div
        className={`mt-5 text-[1.2rem] text-[#4a4a4a] ${
          loading ? "block" : "hidden"
        }`}
        id="loading"
      >
        <div className="mx-auto my-[10px] h-7.5 w-7.5 animate-spin rounded-full border-3 border-[rgba(74,74,74,0.3)] border-t-[#4a4a4a]"></div>
        正在启动系统...
      </div>
    </div>
  );
};

export default WelcomePage;
