import asyncio
import json
import os
import operator
import re
from typing import Any, Dict, List, Optional

from langchain_openai import ChatOpenAI
from langchain.agents import create_agent
from langchain_core.messages import BaseMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import StateGraph, START, END
from typing_extensions import Annotated, TypedDict

from eeg_music.agent.BaseAgent import BaseAgent
from eeg_music.agent.MusicActionPrompt import SYSTEM_PROMPT
from eeg_music.agent.tools.music_action_tools import (
    ALLOWED_INSTRUMENTS,
    create_music_action_tools,
)


class AgentState(TypedDict):
    messages: Annotated[List[BaseMessage], operator.add]


class MusicActionAgent(BaseAgent):
    """Agent that maps a prompt to a single music action parameter set."""

    def __init__(self, config_path: Optional[str] = None):
        self.config = self._load_config(config_path)

        self.latest_mood: Optional[str] = None
        self.latest_mood_reason: Optional[str] = None
        self.latest_action: Optional[Dict[str, Any]] = None

        self.llm = self._create_llm()
        self.tools = self._create_tools()
        self.agent = self._create_agent()

        print(
            "[MusicActionAgent] Ready (model: "
            f"{self.config.get('model', 'deepseek-chat')})"
        )

    def _load_config(self, config_path: Optional[str] = None) -> Dict[str, Any]:
        if config_path is None:
            config_path = os.path.join(os.path.dirname(__file__), "config.json")
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return {}

    def _create_llm(self) -> ChatOpenAI:
        api_key = (
            self.config.get("OPENAI_API_KEY")
            or self.config.get("api_key")
            or os.getenv("OPENAI_API_KEY")
            or os.getenv("DEEPSEEK_API_KEY")
            or ""
        )
        base_url = (
            self.config.get("base_url")
            or os.getenv("DEEPSEEK_BASE_URL")
            or "https://api.deepseek.com"
        )
        model = self.config.get("model") or os.getenv("DEEPSEEK_MODEL") or "deepseek-chat"
        return ChatOpenAI(
            api_key=api_key,
            base_url=base_url,
            model=model,
            temperature=0.7,
        )

    def _create_tools(self) -> List[Any]:
        return create_music_action_tools(self)

    def _create_agent(self) -> Any:
        agent = create_agent(
            self.llm,
            system_prompt=SYSTEM_PROMPT,
            tools=self.tools,
        )

        builder = StateGraph(AgentState)
        builder.add_node("music_agent", agent)
        builder.add_edge(START, "music_agent")
        builder.add_edge("music_agent", END)
        return builder.compile(checkpointer=InMemorySaver())

    async def _call_agent(
        self, input_data: Any, context: Optional[Dict[str, Any]] = None
    ) -> Any:
        context = context or {}
        messages = [HumanMessage(content=str(input_data))]
        result = await self.agent.ainvoke(
            {"messages": messages},
            config={
                "configurable": {
                    "thread_id": context.get("thread_id", "music_action"),
                    "max_iterations": 10,
                },
                "recursion_limit": 15,
            },
        )

        if "messages" in result and result["messages"]:
            last_message = result["messages"][-1]
            output_text = (
                last_message.content
                if hasattr(last_message, "content")
                else str(last_message)
            )
        else:
            output_text = str(result)

        return {"output": output_text}

    async def generate_action(self, prompt: str, thread_id: str = "music_action"):
        self.latest_action = None
        self.latest_mood = None
        self.latest_mood_reason = None

        response = await self._call_agent(prompt, {"thread_id": thread_id})
        if self.latest_action:
            return self.latest_action

        return self._parse_action_from_text(response.get("output", ""))

    async def run(self) -> None:
        try:
            print("[MusicActionAgent] Interactive mode. Ctrl+C to exit.")
            while True:
                prompt = await asyncio.to_thread(input, "prompt> ")
                if not prompt.strip():
                    continue
                action = await self.generate_action(prompt)
                print(json.dumps(action, ensure_ascii=False))
        except KeyboardInterrupt:
            print("\n[MusicActionAgent] Stopped.")

    def _parse_action_from_text(self, text: str) -> Dict[str, Any]:
        raw = self._extract_json(text)
        if not raw:
            return self._default_action()
        return self._sanitize_action(raw)

    def _extract_json(self, text: str) -> Optional[Dict[str, Any]]:
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass

        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            return None
        return None

    def _sanitize_action(self, data: Dict[str, Any]) -> Dict[str, Any]:
        def clamp(value: Any, min_value: float, max_value: float, default: float) -> float:
            try:
                num = float(value)
            except (TypeError, ValueError):
                return default
            return min(max(num, min_value), max_value)

        instrument = str(data.get("instrument", "piano")).strip().lower()
        if instrument not in ALLOWED_INSTRUMENTS:
            instrument = "piano"

        return {
            "rate": clamp(data.get("rate", 1.0), 0.25, 4.0, 1.0),
            "duration": clamp(data.get("duration", 0.8), 0.1, 3.0, 0.8),
            "intensity": clamp(data.get("intensity", 0.7), 0.0, 1.0, 0.7),
            "cutoff": clamp(data.get("cutoff", 0.4), 0.0, 1.0, 0.4),
            "reverb": clamp(data.get("reverb", 0.2), 0.0, 1.0, 0.2),
            "instrument": instrument,
        }

    def _default_action(self) -> Dict[str, Any]:
        return {
            "rate": 1.0,
            "duration": 0.8,
            "intensity": 0.7,
            "cutoff": 0.4,
            "reverb": 0.2,
            "instrument": "piano",
        }


async def main():
    agent = MusicActionAgent()
    await agent.run()


if __name__ == "__main__":
    asyncio.run(main())
