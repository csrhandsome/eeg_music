import { useCallback, useEffect, useRef, useState } from "react";
import P5Overlay from "../components/P5Overlay";
import { navigate } from "../routes/navigation";
import GlassSurface from "../components/GlassSurface";

const AiGeneratePage = () => {
  const [prompt, setPrompt] = useState("");
  const [promptModalOpen, setPromptModalOpen] = useState(false);
  const [loadingModalOpen, setLoadingModalOpen] = useState(false);
  const [successModalOpen, setSuccessModalOpen] = useState(false);
  const [aiGenerationActive, setAiGenerationActive] = useState(false);
  const socketRef = useRef<any>(null);

  const showPromptModal = useCallback(() => setPromptModalOpen(true), []);
  const closePromptModal = useCallback(() => setPromptModalOpen(false), []);
  const showLoadingModal = useCallback(() => setLoadingModalOpen(true), []);
  const hideLoadingModal = useCallback(() => setLoadingModalOpen(false), []);
  const showSuccessModal = useCallback(() => setSuccessModalOpen(true), []);
  const hideSuccessModal = useCallback(() => setSuccessModalOpen(false), []);

  const handleAIMusicResponse = useCallback(
    (data: any) => {
      hideLoadingModal();
      setAiGenerationActive(false);
      if (data.success) {
        showSuccessModal();
        window.setTimeout(() => {
          hideSuccessModal();
        }, 3000);
      } else {
        alert(`AI音乐生成失败: ${data.message || "未知错误"}`);
      }
    },
    [hideLoadingModal, hideSuccessModal, showSuccessModal]
  );

  const handleAIGenerationError = useCallback(
    (data: any) => {
      hideLoadingModal();
      setAiGenerationActive(false);
      alert(`AI音乐生成失败: ${data.message || "未知错误"}`);
    },
    [hideLoadingModal]
  );

  const generateMusic = useCallback(() => {
    const trimmed = prompt.trim();
    if (!trimmed) {
      alert("请输入音乐生成提示！");
      return;
    }
    if (aiGenerationActive) {
      alert("AI正在生成中,请稍候...");
      return;
    }

    setAiGenerationActive(true);
    showLoadingModal();

    if (window.musicGame?.socket?.connected) {
      window.musicGame.socket.emit("message", {
        type: "ai_music_prompt",
        data: trimmed,
        timestamp: Date.now(),
      });
      closePromptModal();
      setPrompt("");
    } else {
      setAiGenerationActive(false);
      hideLoadingModal();
      alert("Socket.IO连接未建立，请稍后再试！");
    }
  }, [aiGenerationActive, closePromptModal, hideLoadingModal, prompt, showLoadingModal]);

  const cancelPrompt = useCallback(() => {
    closePromptModal();
    setPrompt("");
  }, [closePromptModal]);

  useEffect(() => {
    const openTimer = window.setTimeout(() => {
      showPromptModal();
    }, 500);
    return () => {
      window.clearTimeout(openTimer);
    };
  }, [showPromptModal]);

  useEffect(() => {
    const keyHandler = (event: KeyboardEvent) => {
      if (event.code === "Space" && event.target === document.body) {
        event.preventDefault();
        showPromptModal();
      }
      if (event.key === "Escape") {
        closePromptModal();
        hideLoadingModal();
        hideSuccessModal();
      }
    };

    document.addEventListener("keydown", keyHandler);
    return () => {
      document.removeEventListener("keydown", keyHandler);
    };
  }, [closePromptModal, hideLoadingModal, hideSuccessModal, showPromptModal]);

  useEffect(() => {
    const clickHandler = (event: MouseEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && (target === document.body || target.id === "p5-canvas-container")) {
        showPromptModal();
      }
    };
    document.addEventListener("click", clickHandler);
    return () => {
      document.removeEventListener("click", clickHandler);
    };
  }, [showPromptModal]);

  useEffect(() => {
    const interval = window.setInterval(() => {
      if (window.musicGame?.socket && !socketRef.current) {
        socketRef.current = window.musicGame.socket;
        socketRef.current.on("ai_music_confirmation", handleAIMusicResponse);
        socketRef.current.on("ai_generation_error", handleAIGenerationError);
      }
    }, 1000);

    return () => {
      window.clearInterval(interval);
      if (socketRef.current) {
        socketRef.current.off("ai_music_confirmation", handleAIMusicResponse);
        socketRef.current.off("ai_generation_error", handleAIGenerationError);
      }
    };
  }, [handleAIMusicResponse, handleAIGenerationError]);

  return (
    <>
      <P5Overlay />

      <button
        onClick={() => navigate("/play")}
        title="返回主页"
        className="fixed left-5 top-5 z-1000 bg-transparent p-0 transition-transform hover:scale-105"
      >
        <img src="/assets/back.svg" alt="返回" className="h-8 w-8" />
      </button>

      <div
        className={`fixed inset-0 z-1000 items-center justify-center bg-black/30 ${
          promptModalOpen ? "flex" : "hidden"
        }`}
        id="ai-prompt-modal"
      >
        <GlassSurface
          className="flex h-57.5 w-97.5 max-w-[90vw] flex-col items-center justify-center rounded-lg p-5 text-center"
          cornerRadius={10}
        >
          <div className="mb-2 text-base font-bold text-[#333]">AI音乐生成</div>
          <div className="mb-4 text-xs text-[#666]">描述你想要的音乐,DeepSeek将为你创作</div>
          <input
            type="text"
            className="mb-4 w-full rounded-lg border-2 border-[#ddd] bg-white px-2 py-2 text-sm text-black placeholder:text-[#333]/80 focus:border-[#cbb9aa] focus:outline-none"
            id="ai-prompt-input"
            placeholder="例如：创作一首快乐的小曲子..."
            maxLength={200}
            value={prompt}
            onChange={(event) => setPrompt(event.target.value)}
            onKeyPress={(event) => {
              if (event.key === "Enter") {
                generateMusic();
              }
            }}
          />
          <div className="flex w-full flex-col gap-2">
            <button
              className="w-full rounded-lg bg-[#dcc7b5] px-6 py-2.5 text-sm font-bold text-white transition-colors hover:bg-[#d0bbaa]"
              onClick={generateMusic}
            >
              生成音乐
            </button>
            <button
              className="w-full rounded-lg border border-[#ddd] bg-white px-6 py-2.5 text-sm font-bold text-[#333] transition-colors hover:bg-[#f3f3f3]"
              onClick={cancelPrompt}
            >
              取消
            </button>
          </div>
        </GlassSurface>
      </div>

      <div
        className={`fixed inset-0 z-1000 items-center justify-center bg-black/30 ${
          successModalOpen ? "flex" : "hidden"
        }`}
        id="generation-success-modal"
      >
        <GlassSurface
          className="flex h-47.5 w-97.5 max-w-[90vw] flex-col items-center justify-center rounded-lg p-5 text-center"
          cornerRadius={10}
        >
          <div className="mb-2 text-lg font-bold text-[#333]">保存成功！</div>
          <div className="text-sm text-[#666]">请在心音轨迹中查看</div>
        </GlassSurface>
      </div>

      <div
        className={`fixed inset-0 z-1000 items-center justify-center bg-black/30 ${
          loadingModalOpen ? "flex" : "hidden"
        }`}
        id="ai-loading-modal"
      >
        <GlassSurface
          className="flex h-47.5 w-97.5 max-w-[90vw] flex-col items-center justify-center rounded-lg p-5 text-center"
          cornerRadius={10}
        >
          <div className="mb-2 text-lg font-bold text-[#333]">AI正在创作中...</div>
          <div className="text-sm text-[#666]">请稍候，这可能需要几秒钟</div>
        </GlassSurface>
      </div>
    </>
  );
};

export default AiGeneratePage;
