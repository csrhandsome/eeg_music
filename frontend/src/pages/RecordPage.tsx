import { useCallback, useEffect, useRef, useState } from "react";
import P5Overlay from "../components/P5Overlay";
import { navigate } from "../routes/navigation";
import GlassSurface from "../components/GlassSurface";

type RecordingState = "stopped" | "recording" | "paused";

const formatTime = (ms: number) => {
  const hours = Math.floor(ms / 3600000);
  const minutes = Math.floor((ms % 3600000) / 60000);
  const seconds = Math.floor((ms % 60000) / 1000);
  return `${hours.toString().padStart(2, "0")}:${minutes
    .toString()
    .padStart(2, "0")}:${seconds.toString().padStart(2, "0")}`;
};

const RecordPage = () => {
  const [recordingState, setRecordingState] =
    useState<RecordingState>("stopped");
  const [pausedByStop, setPausedByStop] = useState(false);
  const [timerDisplay, setTimerDisplay] = useState("00:00:00");
  const [filenameModalOpen, setFilenameModalOpen] = useState(false);
  const [successModalOpen, setSuccessModalOpen] = useState(false);
  const [pauseOverlayOpen, setPauseOverlayOpen] = useState(false);
  const [filename, setFilename] = useState("");

  const totalElapsedRef = useRef(0);
  const lastStartRef = useRef<number | null>(null);
  const successTimeoutRef = useRef<number | null>(null);

  const sendRecordingState = useCallback((state: string, action?: string) => {
    if (window.musicGame?.socket?.connected) {
      window.musicGame.socket.emit("message", {
        type: "recording_state",
        data: {
          state,
          action,
          timestamp: Date.now(),
        },
      });
    }
  }, []);

  const pauseRecording = useCallback(() => {
    if (recordingState === "recording" && lastStartRef.current) {
      totalElapsedRef.current += Date.now() - lastStartRef.current;
      lastStartRef.current = null;
    }
  }, [recordingState]);

  const resumeRecording = useCallback(() => {
    lastStartRef.current = Date.now();
  }, []);

  useEffect(() => {
    if (recordingState !== "recording") return;

    const interval = window.setInterval(() => {
      const elapsed =
        totalElapsedRef.current +
        (lastStartRef.current ? Date.now() - lastStartRef.current : 0);
      setTimerDisplay(formatTime(elapsed));
    }, 1000);

    return () => {
      window.clearInterval(interval);
    };
  }, [recordingState]);

  const startRecord = useCallback(() => {
    if (recordingState === "stopped") {
      totalElapsedRef.current = 0;
      setTimerDisplay("00:00:00");
      setRecordingState("recording");
      resumeRecording();
      sendRecordingState("recording", "start");
      return;
    }

    if (recordingState === "recording") {
      setRecordingState("paused");
      pauseRecording();
      sendRecordingState("paused", "filename_modal_open");
      setFilenameModalOpen(true);
    }
  }, [pauseRecording, recordingState, resumeRecording, sendRecordingState]);

  const stopRecord = useCallback(() => {
    if (recordingState === "recording" && !pausedByStop) {
      setPausedByStop(true);
      pauseRecording();
      sendRecordingState("paused", "stop_button");
      setPauseOverlayOpen(true);
      return;
    }

    if (pausedByStop) {
      setPausedByStop(false);
      setPauseOverlayOpen(false);
      setRecordingState("recording");
      resumeRecording();
      sendRecordingState("recording", "resume");
    }
  }, [pausedByStop, pauseRecording, recordingState, resumeRecording, sendRecordingState]);

  const confirmFilename = useCallback(() => {
    const trimmed = filename.trim();
    if (!trimmed) return;

    if (window.musicGame?.socket?.connected) {
      window.musicGame.socket.emit("message", {
        type: "save_filename",
        data: trimmed,
        timestamp: Date.now(),
      });
    }

    sendRecordingState("stopped", "save_and_finish");
    setFilenameModalOpen(false);
    setSuccessModalOpen(true);

    if (successTimeoutRef.current) {
      window.clearTimeout(successTimeoutRef.current);
    }
    successTimeoutRef.current = window.setTimeout(() => {
      setSuccessModalOpen(false);
    }, 1500);

    setRecordingState("stopped");
    totalElapsedRef.current = 0;
    lastStartRef.current = null;
    setPausedByStop(false);
    setTimerDisplay("00:00:00");
    setFilename("");
  }, [filename, sendRecordingState]);

  const cancelFilename = useCallback(() => {
    setFilenameModalOpen(false);
    if (recordingState === "paused") {
      setRecordingState("recording");
      resumeRecording();
      sendRecordingState("recording", "cancel_filename_continue");
    }
  }, [recordingState, resumeRecording, sendRecordingState]);

  const quitRecord = useCallback(() => {
    if (recordingState === "recording") {
      stopRecord();
    }
    navigate("/play");
  }, [recordingState, stopRecord]);

  useEffect(() => {
    return () => {
      if (successTimeoutRef.current) {
        window.clearTimeout(successTimeoutRef.current);
      }
    };
  }, []);

  return (
    <>
      <P5Overlay />

      <div className="fixed left-1/2 top-5 z-[900] -translate-x-1/2">
        <div className="relative h-[50px] w-[190px]">
          <GlassSurface
            className="rounded-lg text-lg font-bold text-[#333]"
            cornerRadius={10}
            padding="0px"
            style={{ position: "absolute", top: "50%", left: "50%" }}
          >
            <div className="flex h-[50px] w-[190px] items-center justify-center">
              <span id="timer-display">{timerDisplay}</span>
            </div>
          </GlassSurface>
        </div>
      </div>

      <div
        className={`fixed inset-0 z-[1000] items-center justify-center bg-black/20 ${
          filenameModalOpen ? "flex" : "hidden"
        }`}
        id="filename-modal"
      >
        <div className="relative h-57.5 w-[min(24.375rem,90vw)]">
          <GlassSurface
            className="rounded-lg text-[#111]"
            cornerRadius={10}
            overLight={false}
            padding="0px"
            style={{ position: "absolute", top: "50%", left: "50%" }}
          >
            <div className="flex h-57.5 w-[min(24.375rem,90vw)] flex-col items-center justify-center rounded-lg px-5 text-center">
              <div className="mb-2 text-base font-bold text-[#111]">文件命名</div>
              <div className="mb-4 text-xs text-black/60">文件名称将会显示在心音轨迹中</div>
              <input
                type="text"
                className="mb-4 w-full rounded-lg border-2 border-black/10 bg-white/90 px-2 py-2 text-sm text-black placeholder:text-black/40 focus:border-black/30 focus:outline-none"
                id="filename-input"
                placeholder="输入文字......"
                maxLength={100}
                value={filename}
                onChange={(event) => setFilename(event.target.value)}
              />
              <div className="flex w-full flex-col gap-2">
                <button
                  className="w-full rounded-lg bg-[#dcc7b5] px-6 py-2.5 text-sm font-bold text-black transition-colors hover:bg-[#d0bbaa]"
                  onClick={confirmFilename}
                >
                  确认
                </button>
                <button
                  className="w-full rounded-lg border border-black/10 bg-white/90 px-6 py-2.5 text-sm font-bold text-black transition-colors hover:bg-white"
                  onClick={cancelFilename}
                >
                  取消
                </button>
              </div>
            </div>
          </GlassSurface>
        </div>
      </div>

      <div
        className={`fixed inset-0 z-[1000] items-center justify-center bg-black/30 ${
          successModalOpen ? "flex" : "hidden"
        }`}
        id="success-modal"
      >
        <div className="relative h-47.5 w-[min(24.375rem,90vw)]">
          <GlassSurface
            className="rounded-lg text-[#333]"
            cornerRadius={10}
            padding="0px"
            style={{ position: "absolute", top: "50%", left: "50%" }}
          >
            <div className="flex h-47.5 w-[min(24.375rem,90vw)] flex-col items-center justify-center rounded-lg px-5 text-center">
              <div className="mb-2 text-lg font-bold text-[#333]">保存成功！</div>
              <div className="text-sm text-[#666]">请在心音轨迹中查看</div>
            </div>
          </GlassSurface>
        </div>
      </div>

      <div
        className={`fixed inset-0 z-[1000] items-center justify-center bg-black/30 ${
          pauseOverlayOpen ? "flex" : "hidden"
        }`}
        id="pause-overlay"
      >
        <div className="relative h-47.5 w-[min(24.375rem,90vw)]">
          <GlassSurface
            className="rounded-lg text-[#333]"
            cornerRadius={10}
            padding="0px"
            style={{ position: "absolute", top: "50%", left: "50%" }}
          >
            <div className="flex h-47.5 w-[min(24.375rem,90vw)] flex-col items-center justify-center rounded-lg px-5 text-center">
              <div className="mb-2 text-lg font-bold text-[#333]">录制已暂停</div>
              <div className="text-sm text-[#666]">点击继续按钮恢复录制</div>
            </div>
          </GlassSurface>
        </div>
      </div>

      <div className="fixed bottom-5 left-1/2 z-[1000] flex -translate-x-1/2 items-center gap-[30px]">
        <button
          onClick={quitRecord}
          title="退出"
          className="cursor-pointer bg-transparent p-0 transition-transform hover:scale-110"
        >
          <img src="/assets/quit.svg" alt="退出" className="h-15 w-15" />
        </button>

        <button
          onClick={startRecord}
          title="开始录制"
          className="cursor-pointer bg-transparent p-0 transition-transform hover:scale-[1.3] scale-[1.2]"
        >
          <img
            src="/assets/start_record.svg"
            alt="开始录制"
            className="h-17.5 w-17.5"
          />
        </button>

        <button
          onClick={stopRecord}
          title={pausedByStop ? "继续录制" : "停止录制"}
          className="cursor-pointer bg-transparent p-0 transition-transform hover:scale-110"
        >
          <img
            src={pausedByStop ? "/assets/start_play.png" : "/assets/stop.svg"}
            alt="停止录制"
            className="h-15 w-15"
          />
        </button>
      </div>
    </>
  );
};

export default RecordPage;
