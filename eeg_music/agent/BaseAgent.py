"""
BaseAgent - 纯抽象Agent基类

设计目标:
1. 定义统一的Agent接口规范
2. 不包含任何业务逻辑
3. 子类实现所有抽象方法
4. 支持多种Agent实现（LangChain、LangGraph、原生等）
"""

from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional


class BaseAgent(ABC):
    """
    Agent抽象基类 - 纯接口定义

    子类必须实现:
    1. _create_llm() - 创建LLM实例
    2. _create_tools() - 创建工具列表
    3. _create_agent() - 创建Agent执行器
    4. _call_agent() - 调用Agent生成响应
    5. run() - 主运行循环
    """

    # ==================== 抽象方法（子类必须实现） ====================

    @abstractmethod
    def _create_llm(self) -> Any:
        """
        创建LLM实例

        Returns:
            LLM实例（ChatOpenAI等）

        示例:
            return ChatOpenAI(
                api_key=config["OPENAI_API_KEY"],
                base_url="https://api.deepseek.com",
                model="deepseek-chat",
            )
        """
        pass

    @abstractmethod
    def _create_tools(self) -> List[Any]:
        """
        创建工具列表

        Returns:
            工具列表（LangChain Tool对象）

        示例:
            tools = []
            tools.extend(create_data_query_tools(self))
            tools.extend(create_reasoning_tools(self))
            return tools
        """
        pass

    @abstractmethod
    def _create_agent(self) -> Any:
        """
        创建Agent执行器

        Returns:
            Agent执行器（AgentExecutor, StateGraph等）

        示例（LangChain）:
            from langchain.agents import create_agent
            return create_agent(
                self.llm,
                system_prompt=SYSTEM_PROMPT,
                tools=self.tools,
                middleware=self._create_middleware()
            )

        示例（LangGraph）:
            from langgraph.graph import StateGraph
            builder = StateGraph(AgentState)
            builder.add_node("main", agent)
            builder.add_edge(START, "main")
            builder.add_edge("main", END)
            return builder.compile(checkpointer=InMemorySaver())
        """
        pass

    @abstractmethod
    async def _call_agent(
        self,
        input_data: Any,
        context: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """
        调用Agent生成响应

        Args:
            input_data: 输入数据（可以是字符串、消息列表等）
            context: 上下文信息

        Returns:
            Agent的响应结果

        示例（LangChain）:
            response = await self.agent.ainvoke({
                "input": input_data,
                **context
            })
            return response

        示例（LangGraph）:
            result = await self.agent.ainvoke(
                {"messages": [HumanMessage(content=input_data)]},
                config={"configurable": {"thread_id": "session_1"}}
            )
            return result["messages"][-1].content
        """
        pass

    @abstractmethod
    async def run(self) -> None:
        """
        主运行循环

        子类实现具体的业务逻辑，例如:
        - 语音识别 → Agent推理 → 执行操作
        - 文本输入 → Agent推理 → 返回结果
        - 批处理任务

        示例:
            while True:
                user_input = await self.get_input()
                response = await self._call_agent(user_input)
                await self.handle_response(response)
        """
        pass

    # ==================== 可选方法（子类可以重写） ====================

    def _create_middleware(self) -> List[Any]:
        """
        创建中间件列表（可选）

        Returns:
            中间件列表（默认返回空列表）

        示例:
            from langchain.agents.middleware import (
                SummarizationMiddleware,
                ToolRetryMiddleware
            )
            return [
                SummarizationMiddleware(model=self.llm),
                ToolRetryMiddleware(max_retries=3)
            ]
        """
        return []
