import { useEffect, useRef, useState } from "react";
import type { HandLandmarker } from "@mediapipe/tasks-vision";
import { splitPalms, heightFraction } from "../logic/palms";
import { Stroke } from "../logic/conductor";
import { PENTATONIC_NOTES } from "../logic/HybridAudioEngine";

type Props = {
  onTap: () => void;
  onPitch: (position: number) => void;
  onRelease: () => void;
  onClose: () => void;
  zone: number | null;
};

export default function HandCamera({
  onTap,
  onPitch,
  onRelease,
  onClose,
  zone,
}: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const [span, setSpan] = useState(0.6);
  const [status, setStatus] = useState("正在请求摄像头权限…");
  const [palms, setPalms] = useState<ReturnType<typeof splitPalms>>({});
  const actions = useRef({ onTap, onPitch, onRelease, onClose, span });
  useEffect(() => {
    actions.current = { onTap, onPitch, onRelease, onClose, span };
  });
  useEffect(() => {
    const view = video.current!;
    let model: HandLandmarker | undefined, stream: MediaStream | undefined;
    let stopped = false,
      frame = 0,
      lastTime = -1,
      lastLeft = -Infinity,
      lastRight = -Infinity;
    let stroke = new Stroke(),
      pitch: number | undefined;
    function silence() {
      if (pitch !== undefined) actions.current.onRelease();
      pitch = undefined;
    }
    function cleanup() {
      stopped = true;
      cancelAnimationFrame(frame);
      stream?.getTracks().forEach((track) => track.stop());
      view.srcObject = null;
      model?.close();
      model = undefined;
      silence();
    }
    function fail(message: string) {
      if (stopped) return;
      cleanup();
      setPalms({});
      setStatus(message);
    }
    function loop() {
      if (stopped || !model) return;
      const now = performance.now();
      if (now - lastRight > 180) silence();
      if (now - lastLeft > 220) stroke = new Stroke();
      if (view.readyState >= 2 && view.currentTime !== lastTime) {
        lastTime = view.currentTime;
        try {
          const hands = splitPalms(model.detectForVideo(view, now).landmarks);
          setPalms(hands);
          const controls = actions.current;
          if (hands.left) {
            lastLeft = now;
            if (stroke.sample(1 - heightFraction(hands.left.y, controls.span)))
              controls.onTap();
          }
          if (hands.right) {
            lastRight = now;
            const pos = heightFraction(hands.right.y, controls.span);
            pitch = pitch === undefined ? pos : pitch + 0.55 * (pos - pitch);
            controls.onPitch(pitch);
          }
        } catch {
          fail("识别中断，请关闭后重试。");
          return;
        }
      }
      frame = requestAnimationFrame(loop);
    }
    async function start() {
      try {
        if (!navigator.mediaDevices?.getUserMedia) {
          fail("请通过 localhost 或 HTTPS 打开演奏台。");
          return;
        }
        const media = await navigator.mediaDevices.getUserMedia({
          video: {
            facingMode: "user",
            width: { ideal: 640 },
            height: { ideal: 480 },
            frameRate: { ideal: 30 },
          },
          audio: false,
        });
        if (stopped) {
          media.getTracks().forEach((t) => t.stop());
          return;
        }
        stream = media;
        media.getVideoTracks()[0].onended = () =>
          fail("摄像头已断开，请关闭后重试。");
        view.srcObject = media;
        await view.play();
        if (stopped) return;
        setStatus("正在加载本地手部模型…");
        const { FilesetResolver, HandLandmarker } =
          await import("@mediapipe/tasks-vision");
        const files = await FilesetResolver.forVisionTasks("/vision-wasm");
        if (stopped) return;
        const detector = await HandLandmarker.createFromOptions(files, {
          baseOptions: { modelAssetPath: "/hand_landmarker.task" },
          runningMode: "VIDEO",
          numHands: 2,
        });
        if (stopped) {
          detector.close();
          return;
        }
        model = detector;
        setStatus("");
        loop();
      } catch (err) {
        fail(
          err instanceof DOMException && err.name === "NotAllowedError"
            ? "未获摄像头权限。请检查浏览器站点设置与 macOS 隐私与安全性 → 摄像头。"
            : stream
              ? "模型加载失败，请刷新后重试。"
              : "无法打开摄像头，请检查设备是否可用。",
        );
      }
    }
    function hidden() {
      if (document.hidden) actions.current.onClose();
    }
    document.addEventListener("visibilitychange", hidden);
    void start();
    return () => {
      document.removeEventListener("visibilitychange", hidden);
      cleanup();
    };
  }, []);
  return (
    <div className="mb-5">
      <div className="relative mx-auto max-w-lg overflow-hidden rounded-xl bg-black">
        <video
          ref={video}
          muted
          playsInline
          className="block min-h-32 w-full -scale-x-100"
        />
        <div className="absolute inset-y-0 left-[45.5%] w-[9%] border-x border-white/30 bg-black/35" />
        <div
          className="absolute inset-x-0"
          style={{ height: span * 100 + "%", top: (1 - span) * 50 + "%" }}
        >
          {[32, 72].map((top) => (
            <div
              key={top}
              className="absolute w-[45.5%] border-t-2 border-dashed border-teal-300"
              style={{ top: top + "%" }}
            />
          ))}
          <div className="absolute inset-y-0 right-0 flex w-[45.5%] flex-col-reverse">
            {PENTATONIC_NOTES.map((n, i) => (
              <div
                key={n.name}
                className={
                  "flex flex-1 items-center justify-end border-y border-white/40 pr-3 text-xs " +
                  (zone === i ? "bg-indigo-500/65" : "bg-indigo-900/20")
                }
              >
                {n.name}
              </div>
            ))}
          </div>
        </div>
        {Object.entries(palms).map(([id, p]) => (
          <span
            key={id}
            className={
              "absolute size-5 -translate-1/2 rounded-full border-2 border-white " +
              (id === "left" ? "bg-teal-400" : "bg-indigo-400")
            }
            style={{ top: p.y * 100 + "%", left: p.x * 100 + "%" }}
          />
        ))}
      </div>
      <p role="status" className="mt-2 text-center text-sm">
        {status ||
          [
            palms.left ? "左区已识别" : "左区等待挥拍",
            palms.right ? "右区已识别" : "右区等待主旋律",
          ].join(" · ")}
      </p>
      <label className="flex items-center justify-center gap-2 text-xs">
        演奏高度{" "}
        <input
          type="range"
          min="30"
          max="90"
          value={Math.round(span * 100)}
          onChange={(e) => setSpan(Number(e.target.value) / 100)}
        />
        {Math.round(span * 100)}%
      </label>
      <p className="mt-2 text-center text-xs text-slate-300">
        镜像预览 ·
        左掌从上向下跨过两条虚线打拍，右掌升降换音。移出右区停音，停挥后鼓点继续。
      </p>
    </div>
  );
}
