import { useEffect } from "react";
import HybridLivePage from "./pages/HybridLivePage";
import { useHashRoute } from "./routes/useHashRoute";
import WelcomePage from "./pages/WelcomePage";
import PlayPage from "./pages/PlayPage";
import RecordPage from "./pages/RecordPage";
import HistoryPage from "./pages/HistoryPage";
import AiGeneratePage from "./pages/AiGeneratePage";
import { useBackgroundEnhancer } from "./hooks/useBackgroundEnhancer";

const routes = {
  "#/hybrid": <HybridLivePage />,
  "#/live": <HybridLivePage />,
  "#/": <WelcomePage />,
  "#/play": <PlayPage />,
  "#/record": <RecordPage />,
  "#/history": <HistoryPage />,
  "#/ai": <AiGeneratePage />,
} as const;

const routeTitles: Record<string, string> = {
  "#/": "EEG音乐系统 - 欢迎页面",
  "#/play": "EEG音乐系统 - 弹奏页面",
  "#/record": "EEG音乐系统 - 录制页面",
  "#/history": "EEG音乐系统 - 心音轨迹",
  "#/ai": "EEG音乐系统 - AI生成页面",
  "#/hybrid": "EEG音乐系统 - 实时 AI 伴奏试听",
  "#/live": "EEG音乐系统 - 实时 AI 伴奏试听",
};

function App() {
  const route = useHashRoute();
  useBackgroundEnhancer();
  const page = routes[route as keyof typeof routes] ?? <WelcomePage />;

  useEffect(() => {
    document.title = routeTitles[route] ?? routeTitles["#/"];
  }, [route]);

  return (
    <div className="relative min-h-full w-full">
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-0 z-[-3] bg-[radial-gradient(ellipse_at_20%_30%,rgba(255,182,193,0.6)_0%,transparent_50%),radial-gradient(ellipse_at_80%_20%,rgba(173,216,230,0.6)_0%,transparent_50%),radial-gradient(ellipse_at_50%_80%,rgba(255,250,205,0.6)_0%,transparent_50%),linear-gradient(135deg,#ffe4e1_0%,#f0f8ff_35%,#add8e6_65%,#fffacd_100%)] bg-[length:200%_200%,200%_200%,200%_200%,400%_400%] will-change-[background-position] animate-[baseGradient_25s_ease-in-out_infinite]"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-0 z-[-1] bg-[radial-gradient(circle_at_25%_25%,rgba(255,255,255,0.08)_0%,transparent_50%),radial-gradient(circle_at_75%_75%,rgba(255,255,255,0.04)_0%,transparent_50%)]"
      />
      {page}
    </div>
  );
}

export default App;
