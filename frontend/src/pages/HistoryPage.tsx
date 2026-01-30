import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import P5Overlay from "../components/P5Overlay";
import { navigate } from "../routes/navigation";
import GlassSurface from "../components/GlassSurface";

type HistoryFile = {
  name: string;
  size: string;
  lines: string;
};

const HistoryPage = () => {
  const [files, setFiles] = useState<HistoryFile[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const [playbackStatus, setPlaybackStatus] = useState<string | null>(null);
  const [showFileList, setShowFileList] = useState(true);
  const socketRef = useRef<any>(null);

  const hostname = window.location.hostname;
  const socketUrl = `http://${hostname}:5500`;

  const fetchFileList = useCallback(async () => {
    try {
      const response = await fetch(`${socketUrl}/api/files`);
      if (!response.ok) {
        throw new Error(`API请求失败: ${response.status}`);
      }
      const data = await response.json();
      return (data.files || []) as HistoryFile[];
    } catch (error) {
      console.error("获取文件列表失败:", error);
      return [];
    }
  }, [socketUrl]);

  useEffect(() => {
    let isMounted = true;

    const loadFiles = async () => {
      setLoading(true);
      const list = await fetchFileList();
      if (!isMounted) return;
      const sorted = list.sort((a, b) => b.name.localeCompare(a.name));
      setFiles(sorted);
      setLoading(false);
    };

    loadFiles();

    return () => {
      isMounted = false;
    };
  }, [fetchFileList]);

  useEffect(() => {
    if (!window.io) {
      console.warn("Socket.IO 未加载，跳过历史记录连接");
      return;
    }

    const socket = window.io(socketUrl, {
      transports: ["websocket", "polling"],
      timeout: 20000,
      forceNew: true,
    });

    socket.on("file_selection_confirmation", (data: any) => {
      if (data.success) {
        setPlaybackStatus(`正在回放: ${data.selected_file}`);
        setShowFileList(false);
      }
    });

    socket.on("file_info", (data: any) => {
      if (!data.exists) {
        console.warn(`文件不存在: ${data.filename}`);
      }
    });

    socket.on("playback_finished", () => {
      setPlaybackStatus("回放完成");
      setShowFileList(true);
      setSelectedFile(null);
      window.setTimeout(() => setPlaybackStatus(null), 3000);
    });

    socket.on("message", (data: any) => {
      if (window.musicGame && data.playback_mode) {
        window.musicGame.processArduinoData(data);
      }
    });

    socket.on("error", (data: any) => {
      console.error("历史回放错误:", data.message);
    });

    socketRef.current = socket;
    return () => {
      socket.disconnect();
    };
  }, [socketUrl]);

  const selectFile = useCallback(
    (fileName: string) => {
      setSelectedFile(fileName);

      if (socketRef.current?.connected) {
        socketRef.current.emit("message", {
          type: "file_selected",
          data: fileName,
          timestamp: Date.now(),
        });
      } else {
        console.warn("Socket.IO连接未建立，无法发送文件选择事件");
      }
    },
    []
  );

  const fileListContent = useMemo(() => {
    if (loading) {
      return (
        <div className="px-5 py-5 text-center text-sm text-[#7f8c8d]" dir="ltr">
          正在加载文件列表...
        </div>
      );
    }

    if (files.length === 0) {
      return (
        <div className="px-5 py-5 text-center text-sm text-[#7f8c8d]" dir="ltr">
          暂无音乐记录文件
        </div>
      );
    }

    return (
      <div className="space-y-2" dir="ltr">
        {files.map((file) => {
          const isSelected = selectedFile === file.name;
          const baseItemClasses =
            "flex items-center justify-between rounded-lg border px-4 py-3 transition-all duration-300 max-md:flex-col max-md:items-start";
          const defaultItemClasses =
            "border-white/60 bg-white/40 hover:-translate-y-0.5 hover:border-white hover:bg-white/60 hover:shadow-[0_4px_12px_rgba(255,255,255,0.3)]";
          const selectedItemClasses =
            "border-[#4caf50] bg-[rgba(76,175,80,0.7)] text-white shadow-[0_6px_20px_rgba(76,175,80,0.4)] animate-[playingPulse_2s_ease-in-out_infinite]";
          return (
            <div
              key={file.name}
              className={`${baseItemClasses} ${
                isSelected ? selectedItemClasses : defaultItemClasses
              }`}
              onClick={() => selectFile(file.name)}
            >
              <div
                className={`flex-1 whitespace-nowrap ${
                  isSelected ? "font-semibold text-white" : "font-medium text-[#2c3e50]"
                }`}
              >
                {file.name}
              </div>
              <div
                className={`flex flex-col items-end text-xs max-md:items-start max-md:mt-2 ${
                  isSelected ? "text-[#e8f5e8]" : "text-[#7f8c8d]"
                }`}
              >
                <div className="mb-1">{file.size}</div>
                <div className="italic">{file.lines}</div>
              </div>
            </div>
          );
        })}
      </div>
    );
  }, [files, loading, selectFile, selectedFile]);

  return (
    <>
      <P5Overlay />

      <button
        onClick={() => navigate("/play")}
        title="返回播放页面"
        className="fixed left-5 top-5 z-[1000] bg-transparent p-0 transition-transform hover:scale-105"
      >
        <img src="/assets/back.svg" alt="返回" className="h-8 w-8" />
      </button>

      {playbackStatus && (
        <div
          id="playback-status"
          className="fixed left-1/2 top-[70px] z-[1001] -translate-x-1/2 rounded-full border border-white/20 bg-black/80 px-5 py-2.5 text-sm text-white backdrop-blur-md"
        >
          {playbackStatus}
        </div>
      )}

      <div
        className={`fixed left-1/2 top-1/2 z-[100] h-[60%] w-[80%] max-w-[600px] -translate-x-1/2 -translate-y-1/2 flex-col rounded-[15px] border-2 border-white bg-white/30 p-5 shadow-[0_10px_30px_rgba(0,0,0,0.3)] backdrop-blur-[10px] max-md:h-[70%] max-md:w-[95%] max-md:p-4 ${
          showFileList ? "flex" : "hidden"
        }`}
      >
        <div
          className="flex-1 overflow-y-auto overflow-x-hidden rounded-lg border border-white bg-[rgba(248,249,250,0.2)] p-2.5 transition-all duration-300"
          id="file-list"
          dir="rtl"
        >
          {fileListContent}
        </div>
      </div>

      <div className="fixed bottom-2.5 left-1/2 z-[800] flex -translate-x-1/2 items-center gap-3 max-[480px]:gap-2">
        <div className="relative h-[50px] w-[170px] max-[480px]:h-[45px] max-[480px]:w-[150px]">
          <GlassSurface
            className="rounded-xl text-sm font-medium text-[#1e1e1e]"
            cornerRadius={8}
            onClick={() => navigate("/play")}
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
            onClick={() => navigate("/history")}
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

export default HistoryPage;
