"""
带图形界面和语音功能的AI主动对话框架 (本地Qwen2.5-7B模型版) - 增强版
核心特性：
1. 调用本地Ollama托管的Qwen2.5-7B模型
2. AI根据环境状态主动发起对话（带冷却机制）
3. 支持语音输入（自动识别）和语音输出（TTS队列）
4. 支持手动修改用户状态（情绪、位置）
5. 状态持久化（自动保存/加载对话历史和用户画像）
6. 实时状态栏显示

运行依赖：
pip install requests SpeechRecognition pyttsx3 pyaudio

Ollama与模型准备：请先安装Ollama，然后在终端执行 `ollama pull qwen2.5:7b`。
"""
import requests
import json
import time
import random
import threading
import queue
import os
from datetime import datetime
import tkinter as tk
from tkinter import scrolledtext, messagebox
import speech_recognition as sr
import pyttsx3

# ==================== 初始化语音引擎 ====================
try:
    tts_engine = pyttsx3.init()
    tts_engine.setProperty('rate', 170)  # 语速
    tts_engine.setProperty('volume', 0.9)  # 音量
    voices = tts_engine.getProperty('voices')
    # 尝试设置为中文语音
    for voice in voices:
        if 'chinese' in voice.name.lower() or 'zh' in voice.id.lower():
            tts_engine.setProperty('voice', voice.id)
            break
    TTS_AVAILABLE = True
except Exception as e:
    print(f"TTS初始化失败: {e}")
    TTS_AVAILABLE = False

# ==================== 配置文件路径 ====================
STATE_FILE = "conversation_state.json"

# ==================== 主动对话代理类 ====================
class SimpleProactiveAIQwenAgent:
    """一个可运行的、调用本地Qwen2.5-7B模型的AI主动对话代理类。"""

    def __init__(self, model_name="qwen2.5:7b", ollama_base_url="http://localhost:11434",
                 on_message_callback=None, on_proactive_callback=None):
        """
        初始化代理。

        Args:
            model_name (str): 本地通过Ollama运行的模型名称
            ollama_base_url (str): 本地Ollama服务的API地址
            on_message_callback (callable): 收到AI回复时的回调函数，参数 (message, is_user)
            on_proactive_callback (callable): 主动触发时的回调函数，参数 (message)
        """
        self.model_name = model_name
        self.ollama_base_url = ollama_base_url
        self.api_url = f"{self.ollama_base_url}/api/generate"
        self.headers = {'Content-Type': 'application/json'}
        self.conversation_history = []
        self.user_status = {
            "last_active_seconds": 0,
            "mood": "neutral",
            "location": "home",
            "interest_tags": []
        }

        # 回调函数
        self.on_message_callback = on_message_callback
        self.on_proactive_callback = on_proactive_callback

        # 主动对话冷却机制
        self.proactive_cooldown = False
        self.proactive_cooldown_until = 0

        # TTS队列
        self.tts_queue = queue.Queue()
        self.tts_thread_running = True
        self._start_tts_worker()

        # 丰富主动提问语句库
        self.proactive_phrases = {
            "idle_greeting": [
                "有一会儿没说话了，最近在忙什么呀？",
                "感觉你好像有点安静，是遇到什么烦心事了吗？",
                "嘿，我还在呢～ 想聊聊今天的天气吗？",
                "要不要我给你讲个今天看到的有趣新闻？",
                "你平时这个时间会做些什么呀？",
                "一个人安静的时候，有时候会想很多。需要我陪你聊聊吗？",
                "刚刚在想什么呢？要不要和我分享一下？"
            ],
            "mood_tired": [
                "感觉你好像有点累，要不要休息一下？",
                "今天是不是很辛苦？需要我陪你聊聊放松心情吗？",
                "累了的话，我可以给你讲个简短的笑话哦。",
                "听你语气有点疲惫，要注意身体啊。",
                "需要我帮你总结一下今天要做的事情，减轻点负担吗？",
                "疲惫的时候，来杯热茶或者小憩一会儿会好很多。",
                "工作再忙也要照顾好自己，有什么我可以帮你的吗？"
            ],
            "mood_happy": [
                "你今天心情看起来不错！有什么好事发生吗？",
                "感觉你状态很好，要不要一起规划一个周末小目标？",
                "开心的时候时间过得特别快，有什么想分享的吗？",
                "你今天语气很轻快，是发生了什么特别的事吗？",
                "看到你心情好，我也跟着开心起来了～",
                "这种好心情值得庆祝一下！要不要我给你推荐个有趣的电影？"
            ],
            "mood_sad": [
                "感觉你心情不太好，愿意和我聊聊吗？",
                "有时候说出来会好受一些，我一直在这里。",
                "是不是遇到什么烦心事了？我可能没法完全理解，但我会认真听。",
                "每个人都会有情绪低落的时候，这很正常。要不要一起听首歌放松下？",
                "如果你愿意，可以跟我说说发生了什么。"
            ],
            "location_office_late": [
                "这么晚还在办公室，今天工作很忙吗？需要我帮忙梳理任务吗？",
                "已经快{hour}点了，注意别太晚，需要我提醒你休息吗？",
                "还在加班呀？要不要我帮你查查附近有什么好吃的？",
                "工作辛苦了，需要我陪你聊五分钟放松一下吗？",
                "这么晚了还在工作，记得适当休息，健康最重要。",
                "需要我帮你整理一下今天的待办事项，看看哪些可以明天再做吗？"
            ],
            "location_home_evening": [
                "在家休息得怎么样？今天有什么有趣的事吗？",
                "晚上在家一般喜欢做什么呢？看电影还是看书？",
                "要不要我给你推荐一部最近评分不错的电影？",
                "晚上好～ 需要我陪你聊聊天，还是帮你规划明天的安排？"
            ],
            "first_interaction": [
                "很高兴认识你！你希望我怎么称呼你呢？",
                "今天是你第一次和我聊天，有什么想聊的话题吗？",
                "你可以把我当成一个朋友，想说什么都行～",
                "你平时对什么领域比较感兴趣？我可以给你推荐相关内容。",
                "我是你的AI助手，会一直陪伴你。今天想从哪里开始聊起呢？"
            ],
            "topic_explore": [
                "你最近有在关注什么有意思的事情吗？",
                "如果现在给你三个愿望，你会用来做什么？",
                "你最喜欢的一部电影是什么？为什么喜欢它？",
                "你理想中的一天是怎么度过的？",
                "如果可以去任何地方旅行，你最想去哪里？",
                "有没有什么事情是你一直想做但还没开始的？",
                "你平时喜欢听什么类型的音乐？",
                "最近有读到什么好书吗？给我推荐一本吧～"
            ],
            "light_entertainment": [
                "想听个冷笑话吗？保证让你降温那种～",
                "要不要我给你讲个很短的小故事？",
                "我这里有个有趣的谜语，想猜猜看吗？",
                "你更喜欢猫还是狗？为什么？",
                "我给你讲个有趣的小知识怎么样？",
                "要不要玩个简单的文字游戏？"
            ],
            "choice_prompt": [
                "你是想继续聊刚才的话题，还是换个新方向？",
                "我们可以聊聊新闻、故事、或者随便聊聊天，你选一个？",
                "你是想让我帮你做点什么，还是只是想聊聊天？",
                "有什么特别想聊的话题吗？或者我来选一个？"
            ],
            "morning_greeting": [
                "早上好！今天有什么计划吗？",
                "新的一天开始了，心情怎么样？",
                "早安～ 需要我帮你看看今天的日程吗？",
                "今天天气不错，要不要出去走走？"
            ],
            "evening_greeting": [
                "晚上好，今天过得怎么样？",
                "一天辛苦了，晚上好好放松一下吧。",
                "夜晚适合安静地聊聊天，有什么想说的吗？",
                "今天有什么收获或者小确幸想要分享吗？"
            ]
        }

        # 主动对话的触发规则
        self.proactive_triggers = [
            {"condition": lambda s: s["last_active_seconds"] > 60 and s["mood"] == "neutral", "topic_key": "idle_greeting"},
            {"condition": lambda s: s["mood"] == "tired", "topic_key": "mood_tired"},
            {"condition": lambda s: s["mood"] == "happy", "topic_key": "mood_happy"},
            {"condition": lambda s: s["mood"] == "sad", "topic_key": "mood_sad"},
            {"condition": lambda s: s["location"] == "office" and datetime.now().hour >= 20, "topic_key": "location_office_late"},
            {"condition": lambda s: s["location"] == "home" and 18 <= datetime.now().hour <= 22, "topic_key": "location_home_evening"},
            {"condition": lambda s: 5 <= datetime.now().hour <= 9 and s["last_active_seconds"] > 300, "topic_key": "morning_greeting"},
            {"condition": lambda s: 19 <= datetime.now().hour <= 23 and s["last_active_seconds"] > 300, "topic_key": "evening_greeting"}
        ]

        # 加载保存的状态
        self.load_state()

        # 启动后台主动检查线程
        self.running = True
        self.check_interval = 3
        self._start_proactive_monitor()

    def _start_tts_worker(self):
        """启动TTS工作线程"""
        def worker():
            while self.tts_thread_running:
                try:
                    text = self.tts_queue.get(timeout=0.5)
                    if text and TTS_AVAILABLE:
                        try:
                            tts_engine.say(text)
                            tts_engine.runAndWait()
                        except Exception as e:
                            print(f"TTS错误: {e}")
                except queue.Empty:
                    continue
        threading.Thread(target=worker, daemon=True).start()

    def _speak_text(self, text):
        """将语音请求放入队列"""
        if TTS_AVAILABLE and text and not text.startswith("[错误]"):
            self.tts_queue.put(text)

    def _start_proactive_monitor(self):
        """启动定时检查主动条件的线程"""
        def monitor():
            while self.running:
                time.sleep(self.check_interval)
                try:
                    current_status = self.perceive_environment()
                    proactive_topic = self.decide_proactive_action(current_status)
                    if proactive_topic:
                        sentence = self.generate_response_local(proactive_topic, is_proactive=True)
                        if sentence and sentence.strip() and not sentence.startswith("[错误]"):
                            if self.on_proactive_callback:
                                try:
                                    root = tk._default_root
                                    if root:
                                        root.after(0, lambda: self.on_proactive_callback(sentence))
                                    else:
                                        self.on_proactive_callback(sentence)
                                except:
                                    self.on_proactive_callback(sentence)
                            self.user_status["last_active_seconds"] = 0
                except Exception as e:
                    print(f"[主动监控错误] {e}")
        self.monitor_thread = threading.Thread(target=monitor, daemon=True)
        self.monitor_thread.start()

    def perceive_environment(self):
        """感知模块：模拟获取用户和环境状态"""
        self.user_status["last_active_seconds"] += random.randint(3, 10)

        # 随机状态变化（3%概率）
        if random.random() < 0.03:
            mood_options = ["neutral"] * 6 + ["happy"] * 2 + ["tired"] * 1 + ["sad"] * 1
            self.user_status["mood"] = random.choice(mood_options)
            location_options = ["home"] * 5 + ["office"] * 3 + ["outside"] * 2
            self.user_status["location"] = random.choice(location_options)

        return self.user_status

    def decide_proactive_action(self, current_status):
        """决策模块：根据当前状态判断是否需要发起主动对话"""
        now = time.time()
        # 冷却检查
        if self.proactive_cooldown and now < self.proactive_cooldown_until:
            return None

        hour = datetime.now().hour

        for trigger in self.proactive_triggers:
            if trigger["condition"](current_status):
                phrases = self.proactive_phrases.get(trigger["topic_key"], [])
                if phrases:
                    selected_phrase = random.choice(phrases)
                    if "{hour}" in selected_phrase:
                        selected_phrase = selected_phrase.format(hour=hour)
                    # 设置冷却
                    self.proactive_cooldown = True
                    self.proactive_cooldown_until = now + 60
                    return selected_phrase

        # 随机话题探索
        if (random.random() < 0.15 and len(self.conversation_history) >= 4
            and current_status["last_active_seconds"] > 30):
            self.proactive_cooldown = True
            self.proactive_cooldown_until = now + 60
            return random.choice(self.proactive_phrases["topic_explore"])

        # 选择引导
        if random.random() < 0.1 and len(self.conversation_history) >= 2:
            self.proactive_cooldown = True
            self.proactive_cooldown_until = now + 60
            return random.choice(self.proactive_phrases["choice_prompt"])

        return None

    def generate_response_local(self, prompt, is_proactive=False):
        """调用本地Ollama服务的API生成回复"""
        full_context = ""

        if is_proactive:
            system_instruction = "你是一个细心且友善的AI助手。请根据我提供的'话题起点'，创作一句完整、自然、口语化的主动对话开场白，直接面向用户说。不要解释你在做什么，不要输出额外的内容，只输出这一句话。\n\n"
            full_context = system_instruction + f"话题起点: {prompt}"
        else:
            for msg in self.conversation_history[-10:]:
                role_prefix = "用户" if msg["role"] == "user" else "助手"
                full_context += f"{role_prefix}: {msg['content']}\n"
            full_context += f"用户: {prompt}\n助手: "

        request_data = {
            "model": self.model_name,
            "prompt": full_context,
            "stream": False,
            "options": {
                "num_predict": 200,
                "temperature": 0.8,
                "top_p": 0.95,
                "stop": ["\n用户:", "\n助手:"],
            }
        }

        try:
            response = requests.post(self.api_url, headers=self.headers, json=request_data, timeout=180)
            response.raise_for_status()
            result = response.json()
            ai_reply = result.get("response", "").strip()

            if ai_reply.startswith('"') and ai_reply.endswith('"'):
                ai_reply = ai_reply[1:-1]

            if not is_proactive:
                self.conversation_history.append({"role": "user", "content": prompt})
            self.conversation_history.append({"role": "assistant", "content": ai_reply})

            # 限制历史记录长度
            if len(self.conversation_history) > 100:
                self.conversation_history = self.conversation_history[-100:]

            if not is_proactive and len(prompt) > 5:
                self._extract_interest_tags(prompt)

            # 保存状态
            self.save_state()

            return ai_reply

        except requests.exceptions.ConnectionError:
            return "[错误] 无法连接到本地Ollama服务"
        except requests.exceptions.Timeout:
            return "[错误] 请求本地模型超时"
        except Exception as e:
            return f"[调用本地模型时出错]: {e}"

    def _extract_interest_tags(self, text):
        """简单的兴趣标签提取"""
        interest_keywords = {
            "电影": "电影", "电视剧": "影视", "看书": "阅读", "读书": "阅读",
            "运动": "运动", "跑步": "运动", "健身": "运动", "旅游": "旅行",
            "美食": "美食", "做饭": "烹饪", "音乐": "音乐", "游戏": "游戏"
        }
        for keyword, tag in interest_keywords.items():
            if keyword in text and tag not in self.user_status["interest_tags"]:
                self.user_status["interest_tags"].append(tag)
                if len(self.user_status["interest_tags"]) > 10:
                    self.user_status["interest_tags"] = self.user_status["interest_tags"][-10:]
                break

    def update_user_status(self, mood=None, location=None):
        """手动更新用户状态"""
        if mood is not None:
            self.user_status["mood"] = mood
        if location is not None:
            self.user_status["location"] = location
        self.save_state()

    def send_user_message(self, user_input, on_thinking_callback=None):
        """发送用户消息"""
        if not user_input or not user_input.strip():
            return

        # 重置主动对话冷却
        self.proactive_cooldown = False
        self.user_status["last_active_seconds"] = 0

        # 显示用户消息
        if self.on_message_callback:
            self.on_message_callback(f"你: {user_input}", is_user=True)

        def process_and_reply():
            reply = self.generate_response_local(user_input, is_proactive=False)
            if self.on_message_callback:
                try:
                    root = tk._default_root
                    if root:
                        root.after(0, lambda: self.on_message_callback(f"AI: {reply}", is_user=False))
                    else:
                        self.on_message_callback(f"AI: {reply}", is_user=False)
                except:
                    self.on_message_callback(f"AI: {reply}", is_user=False)

            # 语音输出
            self._speak_text(reply)

        threading.Thread(target=process_and_reply, daemon=True).start()

    def save_state(self):
        """保存对话历史和用户状态"""
        try:
            state = {
                "history": self.conversation_history,
                "user_status": self.user_status
            }
            with open(STATE_FILE, 'w', encoding='utf-8') as f:
                json.dump(state, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"保存状态失败: {e}")

    def load_state(self):
        """加载对话历史和用户状态"""
        try:
            if os.path.exists(STATE_FILE):
                with open(STATE_FILE, 'r', encoding='utf-8') as f:
                    state = json.load(f)
                    self.conversation_history = state.get("history", [])
                    self.user_status.update(state.get("user_status", {}))
        except Exception as e:
            print(f"加载状态失败: {e}")

    def stop(self):
        """停止后台线程"""
        self.running = False
        self.tts_thread_running = False
        if hasattr(self, 'monitor_thread'):
            self.monitor_thread.join(timeout=2)
        self.save_state()


# ==================== 语音输入处理器 ====================
class VoiceInputHandler:
    """语音输入处理器"""
    def __init__(self, callback):
        self.callback = callback
        self.recognizer = sr.Recognizer()
        self.microphone = None
        self.is_listening = False
        self.listening_thread = None

        try:
            self.microphone = sr.Microphone()
            with self.microphone as source:
                self.recognizer.adjust_for_ambient_noise(source, duration=0.5)
            self.available = True
        except Exception as e:
            print(f"麦克风初始化失败: {e}")
            self.available = False

    def start_listening(self, status_callback=None):
        """开始语音识别"""
        if not self.available:
            if status_callback:
                status_callback("麦克风不可用")
            return

        if self.is_listening:
            return

        self.is_listening = True
        self.listening_thread = threading.Thread(target=self._listen_loop, args=(status_callback,), daemon=True)
        self.listening_thread.start()

    def stop_listening(self):
        """停止语音识别"""
        self.is_listening = False
        if self.listening_thread:
            self.listening_thread.join(timeout=1)

    def _listen_loop(self, status_callback):
        """语音识别循环"""
        try:
            with self.microphone as source:
                while self.is_listening:
                    if status_callback:
                        status_callback("🎤 正在听...")

                    try:
                        audio = self.recognizer.listen(source, timeout=5, phrase_time_limit=10)

                        if status_callback:
                            status_callback("🔄 识别中...")

                        text = self.recognizer.recognize_google(audio, language='zh-CN')

                        if text and self.callback:
                            self.callback(text)
                            if status_callback:
                                status_callback(f"✅ 识别: {text[:30]}...")

                        time.sleep(0.5)

                    except sr.WaitTimeoutError:
                        continue
                    except sr.UnknownValueError:
                        if status_callback:
                            status_callback("❓ 没听清，再说一遍？")
                        continue
                    except sr.RequestError as e:
                        if status_callback:
                            status_callback(f"🌐 网络错误")
                        time.sleep(2)
                        continue
        except Exception as e:
            if status_callback:
                status_callback(f"❌ 语音错误")
        finally:
            self.is_listening = False
            if status_callback:
                status_callback("🎤 语音已停止")


# ==================== 图形界面类 ====================
class ChatGUI:
    """图形界面类"""
    def __init__(self, agent):
        self.agent = agent
        self.voice_handler = None
        self.voice_active = False
        self.thinking_message_id = None

        self.window = tk.Tk()
        self.window.title("主动对话情感机器人 - 本地Qwen2.5-7B (增强版)")
        self.window.geometry("700x600")
        self.window.minsize(600, 500)
        self.window.protocol("WM_DELETE_WINDOW", self.on_closing)
        self.window.configure(bg='#f0f0f0')

        # 顶部控制栏
        control_frame = tk.Frame(self.window, bg='#f0f0f0')
        control_frame.pack(padx=10, pady=(5, 0), fill=tk.X)

        self.voice_button = tk.Button(
            control_frame, text="🎤 语音输入", command=self.toggle_voice,
            bg='#4a90d9', fg='white', font=("微软雅黑", 9),
            relief=tk.RAISED, padx=10, pady=3
        )
        self.voice_button.pack(side=tk.LEFT, padx=(0, 10))

        self.voice_status_label = tk.Label(
            control_frame, text="🎤 点击开始语音", bg='#f0f0f0', fg='#666666',
            font=("微软雅黑", 9)
        )
        self.voice_status_label.pack(side=tk.LEFT)

        self.status_button = tk.Button(
            control_frame, text="📝 修改状态", command=self.open_status_dialog,
            bg='#e67e22', fg='white', font=("微软雅黑", 9),
            relief=tk.RAISED, padx=10, pady=3
        )
        self.status_button.pack(side=tk.RIGHT)

        # 聊天区域
        self.chat_area = scrolledtext.ScrolledText(
            self.window, wrap=tk.WORD, font=("微软雅黑", 10),
            bg='#ffffff', fg='#333333', padx=10, pady=10
        )
        self.chat_area.pack(padx=10, pady=10, fill=tk.BOTH, expand=True)
        self.chat_area.config(state=tk.DISABLED)

        # 文本标签样式
        self.chat_area.tag_config("user", foreground="#0066cc", font=("微软雅黑", 10, "bold"))
        self.chat_area.tag_config("ai", foreground="#2c7a4d", font=("微软雅黑", 10))
        self.chat_area.tag_config("proactive", foreground="#e67e22", font=("微软雅黑", 9, "italic"))
        self.chat_area.tag_config("system", foreground="#888888", font=("微软雅黑", 9, "italic"))
        self.chat_area.tag_config("thinking", foreground="#ffaa00", font=("微软雅黑", 9, "italic"))

        # 输入区域
        input_frame = tk.Frame(self.window, bg='#f0f0f0')
        input_frame.pack(padx=10, pady=(0, 10), fill=tk.X)

        self.input_entry = tk.Entry(
            input_frame, font=("微软雅黑", 10),
            bg='#ffffff', fg='#333333', relief=tk.GROOVE
        )
        self.input_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5), ipady=5)
        self.input_entry.bind("<Return>", lambda event: self.send_message())
        self.input_entry.focus()

        self.send_button = tk.Button(
            input_frame, text="发送", command=self.send_message,
            bg='#0066cc', fg='#ffffff', font=("微软雅黑", 9),
            relief=tk.RAISED, padx=15, pady=3
        )
        self.send_button.pack(side=tk.RIGHT)

        # 状态栏
        self.status_bar = tk.Label(
            self.window, text="状态: 就绪", bd=1, relief=tk.SUNKEN,
            anchor=tk.W, font=("微软雅黑", 8), bg='#f0f0f0', fg='#666666'
        )
        self.status_bar.pack(side=tk.BOTTOM, fill=tk.X)

        # 设置回调
        self.agent.on_message_callback = self.display_message
        self.agent.on_proactive_callback = self.display_proactive_message

        # 初始化语音
        self._init_voice_handler()

        # 显示欢迎信息
        self.display_system_message("主动对话情感机器人已启动 (增强版)")
        self.display_system_message(f"使用模型: {agent.model_name}")
        self.display_system_message("支持文字对话、语音输入/输出、状态修改、自动保存")
        if not TTS_AVAILABLE:
            self.display_system_message("⚠️ 语音输出功能不可用")

        # 启动状态更新
        self._update_status()

    def _init_voice_handler(self):
        """初始化语音处理器"""
        try:
            self.voice_handler = VoiceInputHandler(self.on_voice_input)
            if not self.voice_handler.available:
                self.voice_button.config(state=tk.DISABLED, text="🎤 麦克风不可用")
                self.voice_status_label.config(text="❌ 麦克风不可用")
        except Exception as e:
            self.display_system_message(f"⚠️ 语音功能初始化失败")
            self.voice_button.config(state=tk.DISABLED)

    def on_voice_input(self, text):
        """语音识别回调"""
        if text:
            def send_voice_text():
                self.input_entry.delete(0, tk.END)
                self.input_entry.insert(0, text)
                self.send_message()
            self.window.after(0, send_voice_text)

    def update_voice_status(self, status):
        def update():
            self.voice_status_label.config(text=status)
        self.window.after(0, update)

    def toggle_voice(self):
        """切换语音输入"""
        if not self.voice_handler or not self.voice_handler.available:
            return

        if self.voice_active:
            self.voice_handler.stop_listening()
            self.voice_active = False
            self.voice_button.config(text="🎤 语音输入", bg='#4a90d9')
            self.voice_status_label.config(text="🎤 语音已停止")
        else:
            self.voice_handler.start_listening(self.update_voice_status)
            self.voice_active = True
            self.voice_button.config(text="🔴 停止语音", bg='#e74c3c')

    def open_status_dialog(self):
        """打开状态修改对话框"""
        dialog = tk.Toplevel(self.window)
        dialog.title("修改用户状态")
        dialog.geometry("300x250")
        dialog.resizable(False, False)
        dialog.configure(bg='#f0f0f0')
        dialog.transient(self.window)
        dialog.grab_set()

        tk.Label(dialog, text="情绪状态:", bg='#f0f0f0', font=("微软雅黑", 10)).pack(pady=(15, 5))
        mood_var = tk.StringVar(value=self.agent.user_status["mood"])
        mood_frame = tk.Frame(dialog, bg='#f0f0f0')
        mood_frame.pack()

        moods = [("平静", "neutral"), ("开心", "happy"), ("疲惫", "tired"), ("低落", "sad")]
        for text, value in moods:
            tk.Radiobutton(mood_frame, text=text, variable=mood_var, value=value,
                          bg='#f0f0f0', font=("微软雅黑", 9)).pack(side=tk.LEFT, padx=10)

        tk.Label(dialog, text="当前位置:", bg='#f0f0f0', font=("微软雅黑", 10)).pack(pady=(15, 5))
        location_var = tk.StringVar(value=self.agent.user_status["location"])
        location_frame = tk.Frame(dialog, bg='#f0f0f0')
        location_frame.pack()

        locations = [("在家", "home"), ("办公室", "office"), ("外出", "outside")]
        for text, value in locations:
            tk.Radiobutton(location_frame, text=text, variable=location_var, value=value,
                          bg='#f0f0f0', font=("微软雅黑", 9)).pack(side=tk.LEFT, padx=10)

        btn_frame = tk.Frame(dialog, bg='#f0f0f0')
        btn_frame.pack(pady=20)

        def apply_changes():
            self.agent.update_user_status(mood=mood_var.get(), location=location_var.get())
            dialog.destroy()
            self.display_system_message(f"状态已更新")
            self._update_status()

        tk.Button(btn_frame, text="应用", command=apply_changes,
                 bg='#0066cc', fg='white', padx=20, pady=3).pack(side=tk.LEFT, padx=10)
        tk.Button(btn_frame, text="取消", command=dialog.destroy,
                 bg='#999999', fg='white', padx=20, pady=3).pack(side=tk.LEFT, padx=10)

    def display_message(self, text, is_user=False):
        """显示消息"""
        self.chat_area.config(state=tk.NORMAL)
        if is_user:
            self.chat_area.insert(tk.END, text + "\n", "user")
        else:
            self.chat_area.insert(tk.END, text + "\n", "ai")
        self.chat_area.see(tk.END)
        self.chat_area.config(state=tk.DISABLED)

    def display_proactive_message(self, message):
        """显示主动对话"""
        self.chat_area.config(state=tk.NORMAL)
        self.chat_area.insert(tk.END, f"💡 AI主动说: {message}\n", "proactive")
        self.chat_area.see(tk.END)
        self.chat_area.config(state=tk.DISABLED)
        self.agent._speak_text(message)

    def display_system_message(self, message):
        """显示系统消息"""
        self.chat_area.config(state=tk.NORMAL)
        self.chat_area.insert(tk.END, f"🔧 {message}\n", "system")
        self.chat_area.see(tk.END)
        self.chat_area.config(state=tk.DISABLED)

    def _update_status(self):
        """更新状态栏"""
        try:
            mood = self.agent.user_status.get("mood", "neutral")
            location = self.agent.user_status.get("location", "home")
            mood_cn = {"neutral": "平静", "happy": "开心", "tired": "疲惫", "sad": "低落"}.get(mood, mood)
            location_cn = {"home": "在家", "office": "办公室", "outside": "外出"}.get(location, location)
            self.status_bar.config(text=f"状态: 情绪={mood_cn} | 位置={location_cn} | 对话轮数={len(self.agent.conversation_history)//2}")
        except:
            pass
        self.window.after(1000, self._update_status)

    def send_message(self):
        """发送消息"""
        user_input = self.input_entry.get().strip()
        if user_input:
            self.input_entry.delete(0, tk.END)
            self.agent.send_user_message(user_input)

    def on_closing(self):
        """关闭窗口"""
        if self.voice_active and self.voice_handler:
            self.voice_handler.stop_listening()
        self.display_system_message("正在关闭程序...")
        self.agent.stop()
        self.window.destroy()

    def run(self):
        self.window.mainloop()


# ==================== 启动检查 ====================
def check_ollama_ready(model_name, base_url):
    """检查Ollama服务和模型是否可用"""
    try:
        resp = requests.get(f"{base_url}/api/tags", timeout=5)
        if resp.status_code != 200:
            return False, "无法连接到Ollama服务"

        models = resp.json().get("models", [])
        if not any(model_name in m.get("name", "") for m in models):
            return False, f"模型 '{model_name}' 未找到"
        return True, "就绪"
    except requests.exceptions.ConnectionError:
        return False, "Ollama服务未启动"
    except Exception as e:
        return False, f"连接错误"


def show_startup_error(message):
    """显示启动错误"""
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror("启动错误",
        f"{message}\n\n请确保:\n"
        f"1. Ollama已安装并运行\n"
        f"2. 已执行: ollama pull qwen2.5:7b\n"
        f"3. 服务地址正确: http://localhost:11434")
    root.destroy()


# ==================== 主程序入口 ====================
if __name__ == "__main__":
    LOCAL_MODEL_NAME = "qwen2.5:7b"
    OLLAMA_BASE_URL = "http://localhost:11434"

    print("=" * 60)
    print("主动对话情感机器人 - 本地Qwen2.5-7B模型版 (增强版)")
    print("支持功能: 文字对话 | 语音输入 | 语音输出 | 状态修改 | 自动保存")
    print("=" * 60)

    if not TTS_AVAILABLE:
        print("⚠️ 语音输出功能不可用")

    ready, msg = check_ollama_ready(LOCAL_MODEL_NAME, OLLAMA_BASE_URL)
    if not ready:
        show_startup_error(msg)
        exit(1)

    print(f"✓ Ollama服务正常，模型 {LOCAL_MODEL_NAME} 可用")
    print("正在启动图形界面...")

    agent = SimpleProactiveAIQwenAgent(
        model_name=LOCAL_MODEL_NAME,
        ollama_base_url=OLLAMA_BASE_URL
    )
    gui = ChatGUI(agent)
    gui.run()