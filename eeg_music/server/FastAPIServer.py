import os
import json
import time
import glob
import asyncio
import threading
from datetime import datetime
from typing import List, Dict, Any, Optional
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from eeg_music.audio.MusicDataRecorder import MusicDataRecorder
from eeg_music.audio.NodePlayer import NodePlayer
from eeg_music.reader.DeepseekReader import DeepseekReader


# FastAPI服务器运行函数（在单独线程中运行）
def run_fastapi_server_thread(arduino_reader, mindwave_reader=None):
    """在单独线程中运行FastAPI服务器的函数"""
    # 创建FastAPIServer实例
    fastapi_server = FastAPIServer()

    # 设置数据读取器
    fastapi_server.set_data_readers(arduino_reader, mindwave_reader)

    # 运行FastAPI服务器
    try:
        print("FastAPI服务器已启动")
        print("请用浏览器打开 visualization/welcomepage.html 查看欢迎页面")
        fastapi_server.run(arduino_reader, mindwave_reader)
    except Exception as e:
        print(f"FastAPI服务器出错: {e}")


class ConnectionManager:
    """WebSocket连接管理器"""

    def __init__(self):
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)
        print(f"客户端已连接. 总连接数: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
        print(f"客户端已断开连接. 总连接数: {len(self.active_connections)}")

    async def send_personal_message(self, message: dict, websocket: WebSocket):
        try:
            await websocket.send_text(json.dumps(message))
        except Exception as e:
            print(f"发送个人消息失败: {e}")

    async def broadcast(self, message: dict):
        for connection in self.active_connections.copy():
            try:
                await connection.send_text(json.dumps(message))
            except Exception as e:
                print(f"广播消息失败: {e}")
                if connection in self.active_connections:
                    self.active_connections.remove(connection)


class FastAPIServer:
    def __init__(self):
        self.app = FastAPI(title="EEG音乐系统", description="基于脑电波的音乐生成系统")

        # 启用CORS支持
        self.app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

        # WebSocket连接管理器
        self.manager = ConnectionManager()

        # 数据读取器
        self.arduino_reader = None
        self.mindwave_reader = None

        # 数据缓存
        self.last_data = {}
        self.data_changed = False

        # 初始化音乐数据记录器
        self.music_recorder = MusicDataRecorder(session_name="default")

        # 录制状态管理
        self.recording_state = "stopped"
        self.recording_action = None

        # 添加音乐播放器和回放状态管理
        self.music_player = NodePlayer(max_sounds=50)
        self.playback_active = False
        self.playback_thread = None

        # 初始化DeepseekReader
        self.deepseek_reader = DeepseekReader(session_name="ai_generated")
        self.deepseek_reader.connect()
        print("DeepseekReader初始化成功")

        # 数据广播任务
        self._broadcast_task = None

        # 设置路由
        self.setup_routes()

    def setup_routes(self):
        """设置HTTP路由和WebSocket"""

        @self.app.get("/")
        async def index():
            """根路径重定向到欢迎页面"""
            visualization_path = self.get_visualization_path()
            welcome_file = os.path.join(visualization_path, "index.html")
            if os.path.exists(welcome_file):
                return FileResponse(welcome_file)
            else:
                raise HTTPException(status_code=404, detail="欢迎页面不存在")

        @self.app.get("/{file_path:path}")
        async def static_files(file_path: str):
            """静态文件服务"""
            visualization_path = self.get_visualization_path()
            full_path = os.path.join(visualization_path, file_path)

            if os.path.exists(full_path) and os.path.isfile(full_path):
                return FileResponse(full_path)
            else:
                raise HTTPException(status_code=404, detail=f"文件不存在: {file_path}")

        @self.app.get("/data/music_notes/{filename}")
        async def music_files(filename: str):
            """音乐记录文件服务"""
            try:
                data_dir = os.path.join(os.getcwd(), "data", "music_notes")
                file_path = os.path.join(data_dir, filename)

                if os.path.exists(file_path):
                    return FileResponse(file_path)
                else:
                    raise HTTPException(
                        status_code=404, detail=f"文件不存在: {filename}"
                    )
            except Exception as e:
                raise HTTPException(status_code=500, detail=f"读取文件时出错: {str(e)}")

        @self.app.get("/api/files")
        async def get_file_list():
            """获取音乐记录文件列表API"""
            try:
                current_dir = os.getcwd()
                data_dir = os.path.join(current_dir, "data", "music_notes")

                print(f"查找文件目录: {data_dir}")

                if not os.path.exists(data_dir):
                    print(f"目录不存在: {data_dir}")
                    raise HTTPException(
                        status_code=404, detail=f"目录不存在: {data_dir}"
                    )

                csv_files = glob.glob(os.path.join(data_dir, "*.csv"))
                print(f"找到 {len(csv_files)} 个CSV文件")

                file_list = []
                for file_path in csv_files:
                    try:
                        file_name = os.path.basename(file_path)
                        file_size = os.path.getsize(file_path)

                        if file_size >= 1024 * 1024:
                            size_str = f"{file_size / (1024 * 1024):.1f}MB"
                        elif file_size >= 1024:
                            size_str = f"{file_size / 1024:.1f}KB"
                        else:
                            size_str = f"{file_size}B"

                        lines = 0
                        try:
                            with open(file_path, "r", encoding="utf-8") as f:
                                lines = sum(1 for _ in f)
                                if lines > 0:
                                    lines -= 1
                        except:
                            lines = 0

                        file_list.append(
                            {"name": file_name, "size": size_str, "lines": lines}
                        )
                        print(f"处理文件: {file_name} - {size_str} - {lines}行")
                    except Exception as e:
                        print(f"处理文件 {file_path} 时出错: {e}")
                        continue

                file_list.sort(key=lambda x: x["name"], reverse=True)
                return {"files": file_list}

            except Exception as e:
                print(f"获取文件列表时出错: {e}")
                import traceback

                traceback.print_exc()
                raise HTTPException(status_code=500, detail=str(e))

        @self.app.get("/api/file/{filename}")
        async def get_file_content(filename: str):
            """获取指定文件的内容"""
            try:
                data_dir = os.path.join(os.getcwd(), "data", "music_notes")
                file_path = os.path.join(data_dir, filename)

                if not os.path.exists(file_path):
                    raise HTTPException(status_code=404, detail="文件不存在")

                with open(file_path, "r", encoding="utf-8") as f:
                    content = f.read()

                return {
                    "filename": filename,
                    "content": content,
                    "size": os.path.getsize(file_path),
                    "lines": len(content.splitlines()),
                }

            except Exception as e:
                raise HTTPException(status_code=500, detail=str(e))

        @self.app.get("/api/status")
        async def get_server_status():
            """获取服务器状态"""
            return {
                "status": "running",
                "connected_clients": len(self.manager.active_connections),
                "arduino_connected": self.arduino_reader is not None,
                "mindwave_connected": self.mindwave_reader is not None,
                "timestamp": time.time(),
            }

        @self.app.websocket("/ws")
        async def websocket_endpoint(websocket: WebSocket):
            """WebSocket连接端点"""
            await self.manager.connect(websocket)

            # 发送欢迎消息
            await self.manager.send_personal_message(
                {"message": "Welcome to the WebSocket server!"}, websocket
            )

            # 发送服务器状态
            await self.manager.send_personal_message(
                {
                    "server_status": {
                        "connected_clients": len(self.manager.active_connections),
                        "timestamp": time.time(),
                    }
                },
                websocket,
            )

            try:
                while True:
                    data = await websocket.receive_text()
                    await self.handle_websocket_message(data, websocket)

            except WebSocketDisconnect:
                self.manager.disconnect(websocket)
            except Exception as e:
                print(f"WebSocket连接错误: {e}")
                self.manager.disconnect(websocket)

        # 设置启动和关闭事件
        @self.app.on_event("startup")
        async def startup_event():
            await self.start_data_broadcast()

        @self.app.on_event("shutdown")
        async def shutdown_event():
            if self._broadcast_task:
                self._broadcast_task.cancel()
                try:
                    await self._broadcast_task
                except asyncio.CancelledError:
                    pass

    async def handle_websocket_message(self, message: str, websocket: WebSocket):
        """处理WebSocket消息"""
        try:
            data = json.loads(message)

            # 处理歌曲名称消息
            if data.get("type") in ["song_name", "recording_song_name"]:
                song_name = data.get("data", "").strip()

                if song_name:
                    print(f"收到歌曲名称: '{song_name}'")
                    self.music_recorder.session_name = song_name
                    print(f"已更新MusicDataRecorder的session_name为: '{song_name}'")

                    await self.manager.send_personal_message(
                        {
                            "type": "song_name_confirmation",
                            "message": f'歌曲名称 "{song_name}" 已收到',
                            "success": True,
                            "song_name": song_name,
                        },
                        websocket,
                    )
                else:
                    await self.manager.send_personal_message(
                        {"type": "error", "message": "歌曲名称不能为空"}, websocket
                    )

            # 处理录制文件名保存消息
            elif data.get("type") == "save_filename":
                filename = data.get("data", "").strip()

                if filename:
                    print(f"收到录制文件名: '{filename}'")
                    self.music_recorder.session_name = filename
                    print(f"已更新MusicDataRecorder的session_name为: '{filename}'")

                    await self.manager.send_personal_message(
                        {
                            "type": "filename_confirmation",
                            "message": f'录制文件名 "{filename}" 已保存',
                            "success": True,
                            "filename": filename,
                            "timestamp": time.time(),
                        },
                        websocket,
                    )
                else:
                    await self.manager.send_personal_message(
                        {"type": "error", "message": "录制文件名不能为空"}, websocket
                    )

            # 处理文件选择消息
            elif data.get("type") == "file_selected":
                filename = data.get("data", "").strip()

                if filename:
                    print(f"用户选择了历史文件: '{filename}'")
                    await self.start_file_playback(filename)

                    await self.manager.send_personal_message(
                        {
                            "type": "file_selection_confirmation",
                            "message": f'已选择文件 "{filename}"，开始回放',
                            "success": True,
                            "selected_file": filename,
                            "timestamp": time.time(),
                        },
                        websocket,
                    )
                else:
                    await self.manager.send_personal_message(
                        {"type": "error", "message": "选择的文件名不能为空"}, websocket
                    )

            # 处理录制状态变化消息
            elif data.get("type") == "recording_state":
                state_data = data.get("data", {})
                new_state = state_data.get("state", "").strip()
                action = state_data.get("action", "")

                if new_state in ["stopped", "recording", "paused"]:
                    print(f"收到录制状态变化: '{new_state}' (action: {action})")

                    self.recording_state = new_state
                    self.recording_action = action

                    if new_state == "recording" and action in [
                        "start",
                        "resume",
                        "cancel_filename_continue",
                    ]:
                        print("  → 开始/继续录制音符数据")
                    elif new_state == "paused" and action in [
                        "filename_modal_open",
                        "stop_button",
                    ]:
                        print("  → 暂停录制音符数据")
                    elif new_state == "stopped" and action == "save_and_finish":
                        print("  → 停止录制并保存文件")
                        self.music_recorder.save_to_file(auto_save_threshold=0)

                    await self.manager.send_personal_message(
                        {
                            "type": "recording_state_confirmation",
                            "message": f'录制状态已更新为 "{new_state}"',
                            "success": True,
                            "state": new_state,
                            "action": action,
                            "timestamp": time.time(),
                        },
                        websocket,
                    )
                else:
                    await self.manager.send_personal_message(
                        {"type": "error", "message": f"无效的录制状态: {new_state}"},
                        websocket,
                    )

            # 处理AI音乐生成提示消息
            elif data.get("type") == "ai_music_prompt":
                prompt = data.get("data", "").strip()

                if prompt:
                    print(f"收到AI音乐生成提示: '{prompt}'")
                    threading.Thread(
                        target=self._handle_ai_music_generation_sync,
                        args=(prompt, websocket),
                        daemon=True,
                    ).start()
                else:
                    await self.manager.send_personal_message(
                        {
                            "type": "ai_generation_error",
                            "message": "AI音乐生成提示不能为空",
                        },
                        websocket,
                    )

            # 处理文件列表请求
            elif data.get("type") == "request_files":
                try:
                    file_list_response = await self.get_file_list()
                    await self.manager.send_personal_message(
                        {"type": "file_list", "data": file_list_response}, websocket
                    )
                except Exception as e:
                    await self.manager.send_personal_message(
                        {"type": "error", "message": f"获取文件列表失败: {str(e)}"},
                        websocket,
                    )

        except Exception as e:
            print(f"处理WebSocket消息时出错: {e}")
            await self.manager.send_personal_message(
                {"type": "error", "message": f"处理消息时出错: {str(e)}"}, websocket
            )

    def get_visualization_path(self):
        """获取前端静态资源目录路径"""
        project_root = os.path.abspath(
            os.path.join(os.path.dirname(os.path.dirname(__file__)), "..")
        )
        dist_path = os.path.join(project_root, "frontend", "dist")
        legacy_path = os.path.join(project_root, "visualization")

        if os.path.exists(dist_path):
            print(f"静态文件服务路径: {dist_path}")
            return dist_path

        print(f"frontend/dist 不存在，回退到旧静态目录: {legacy_path}")
        return legacy_path

    def set_data_readers(self, arduino_reader=None, mindwave_reader=None):
        """设置数据读取器"""
        self.arduino_reader = arduino_reader
        self.mindwave_reader = mindwave_reader
        print(
            f"数据读取器已设置 - Arduino: {arduino_reader is not None}, Mindwave: {mindwave_reader is not None}"
        )

    def get_music_recorder(self):
        """获取音乐数据记录器实例"""
        return self.music_recorder

    def update_session_name(self, session_name):
        """更新音乐数据记录器的session_name"""
        if self.music_recorder:
            self.music_recorder.session_name = session_name
            print(f"通过API更新MusicDataRecorder的session_name为: '{session_name}'")
            return True
        return False

    def get_recording_state(self):
        """获取当前录制状态"""
        return {"state": self.recording_state, "action": self.recording_action}

    def is_recording_active(self):
        """检查是否正在录制"""
        return self.recording_state == "recording"

    async def start_data_broadcast(self):
        """启动数据广播任务"""

        async def broadcast_data():
            while True:
                try:
                    if not self.manager.active_connections:
                        await asyncio.sleep(0.1)
                        continue

                    data_to_send = {}
                    data_changed = False

                    if (
                        self.arduino_reader
                        and hasattr(self.arduino_reader, "current_data")
                        and self.arduino_reader.current_data
                    ):
                        arduino_data = self.arduino_reader.current_data
                        data_to_send.update(arduino_data)

                    if (
                        self.mindwave_reader
                        and hasattr(self.mindwave_reader, "current_data")
                        and self.mindwave_reader.current_data
                    ):
                        mindwave_data = self.mindwave_reader.current_data
                        data_to_send.update(mindwave_data)

                    if data_to_send != self.last_data:
                        data_changed = True
                        self.last_data = data_to_send.copy()

                    if data_changed and data_to_send:
                        data_to_send["timestamp"] = time.time()
                        await self.manager.broadcast(data_to_send)

                    await asyncio.sleep(0.033)  # 约30Hz

                except Exception as e:
                    print(f"数据广播出错: {e}")
                    await asyncio.sleep(1)

        self._broadcast_task = asyncio.create_task(broadcast_data())
        print("数据广播任务已启动")

    async def start_file_playback(self, filename):
        """启动历史文件回放"""
        if self.playback_active:
            print("回放已在进行中，停止当前回放")
            await self.stop_file_playback()

        data_dir = os.path.join(os.getcwd(), "data", "music_notes")
        file_path = os.path.join(data_dir, filename)

        if not os.path.exists(file_path):
            print(f"文件不存在: {file_path}")
            return

        self.playback_active = True

        self.playback_thread = threading.Thread(
            target=self._playback_worker_sync, args=(file_path,), daemon=True
        )
        self.playback_thread.start()
        print(f"开始回放文件: {filename}")

    async def stop_file_playback(self):
        """停止当前回放"""
        self.playback_active = False
        if self.playback_thread and self.playback_thread.is_alive():
            print("等待回放线程结束...")

    def _playback_worker_sync(self, file_path):
        """回放工作线程"""

        def visualization_callback(data):
            if not self.playback_active:
                return

            if self.manager.active_connections:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                loop.run_until_complete(self.manager.broadcast(data))
                loop.close()

        try:
            self.music_player.play_csv_file(
                file_path, data_callback=visualization_callback
            )
        except Exception as e:
            print(f"回放过程中出错: {e}")
        finally:
            self.playback_active = False
            print("回放结束")

            if self.manager.active_connections:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                loop.run_until_complete(
                    self.manager.broadcast(
                        {
                            "type": "playback_finished",
                            "message": "回放已完成",
                            "timestamp": time.time(),
                        }
                    )
                )
                loop.close()

    def _handle_ai_music_generation_sync(self, prompt, websocket):
        """处理AI音乐生成"""
        try:
            print(f"开始处理AI音乐生成: {prompt}")

            if not self.deepseek_reader:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                loop.run_until_complete(
                    self.manager.send_personal_message(
                        {
                            "type": "ai_generation_error",
                            "message": "AI音乐生成服务不可用，请检查DeepSeek API配置",
                        },
                        websocket,
                    )
                )
                loop.close()
                return

            import re

            clean_prompt = re.sub(r"[^\w\s\u4e00-\u9fff]", "", prompt)
            clean_prompt = clean_prompt.replace(" ", "_")
            session_name = clean_prompt[:30] if len(clean_prompt) > 30 else clean_prompt

            print(f"使用prompt作为session_name: '{session_name}'")

            from eeg_music.reader.DeepseekReader import DeepseekReader

            current_reader = DeepseekReader(session_name=session_name)

            music_data = current_reader.generate_music_from_prompt(prompt)

            if not music_data:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                loop.run_until_complete(
                    self.manager.send_personal_message(
                        {
                            "type": "ai_generation_error",
                            "message": "AI未能生成音乐数据，请尝试修改提示词",
                        },
                        websocket,
                    )
                )
                loop.close()
                return

            print(f"AI生成了 {len(music_data)} 个音符")

            filename = current_reader.save_to_csv()
            self._play_ai_generated_music(music_data)
            self._send_ai_music_visualization_data(music_data)

            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(
                self.manager.send_personal_message(
                    {
                        "type": "ai_music_confirmation",
                        "success": True,
                        "message": "AI音乐生成成功",
                        "notes_count": len(music_data),
                        "music_data": music_data,
                        "filename": filename,
                        "prompt": prompt,
                        "timestamp": time.time(),
                    },
                    websocket,
                )
            )
            loop.close()

            print(f"AI音乐生成成功，文件保存为: {filename}")

        except Exception as e:
            print(f"AI音乐生成处理时出错: {e}")
            import traceback

            traceback.print_exc()

            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(
                self.manager.send_personal_message(
                    {
                        "type": "ai_generation_error",
                        "message": f"AI音乐生成处理时出错: {str(e)}",
                    },
                    websocket,
                )
            )
            loop.close()

    def _play_ai_generated_music(self, music_data):
        """播放AI生成的音乐"""
        try:

            def play_music():
                for i, note_data in enumerate(music_data):
                    try:
                        freq = note_data["freq"]
                        duration = note_data["duration"]
                        instrument = note_data["instrument"]
                        intensity = note_data["intensity"]

                        self.music_player.play_wav_note(
                            freq=freq,
                            duration=duration,
                            instrument=instrument,
                            intensity=intensity,
                            wait=False,
                        )

                        if i < len(music_data) - 1:
                            time.sleep(0.1)

                    except Exception as e:
                        print(f"播放音符时出错: {e}")
                        continue

            play_thread = threading.Thread(target=play_music, daemon=True)
            play_thread.start()

        except Exception as e:
            print(f"播放AI生成音乐时出错: {e}")

    def _send_ai_music_visualization_data(self, music_data):
        """发送AI音乐的可视化数据到前端"""
        try:

            def send_visualization():
                for i, note_data in enumerate(music_data):
                    try:
                        visualization_data = {
                            "freq": note_data["freq"],
                            "scale": "AI Generated",
                            "note": hash(note_data["note_name"]) % 8,
                            "distance": 25.0,
                            "potentiometer": note_data["intensity"] * 5.0,
                            "rotary_potentiometer": str(note_data["intensity"] * 5.0),
                            "button_state": 0,
                            "timestamp": time.time(),
                            "ai_generated": True,
                            "note_name": note_data["note_name"],
                            "instrument": note_data["instrument"],
                        }

                        if self.manager.active_connections:
                            loop = asyncio.new_event_loop()
                            asyncio.set_event_loop(loop)
                            loop.run_until_complete(
                                self.manager.broadcast(visualization_data)
                            )
                            loop.close()

                        if i < len(music_data) - 1:
                            time.sleep(0.1)

                    except Exception as e:
                        print(f"发送可视化数据时出错: {e}")
                        continue

            viz_thread = threading.Thread(target=send_visualization, daemon=True)
            viz_thread.start()

        except Exception as e:
            print(f"发送AI音乐可视化数据时出错: {e}")

    def run(self, arduino_reader, mindwave_reader):
        """启动FastAPI服务器"""
        import uvicorn

        server_address = "0.0.0.0"
        http_port = 5501
        print(f"FastAPI服务器启动: http://{server_address}:{http_port}")
        print(f"WebSocket服务器启动: ws://{server_address}:{http_port}/ws")
        uvicorn.run(self.app, host=server_address, port=http_port, log_level="info")


def main():
    """主函数 - 用于测试"""
    server = FastAPIServer()
    try:
        server.run(None, None)
    except KeyboardInterrupt:
        print("\n✅ FastAPI服务器已停止")


if __name__ == "__main__":
    main()
