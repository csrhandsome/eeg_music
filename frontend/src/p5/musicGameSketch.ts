import type { P5CanvasInstance, Sketch } from "@p5-wrapper/react";
import type p5 from "p5";

type P5Image = p5.Image;

type ArduinoData = {
  distance?: number;
  scale?: string;
  note?: number;
  freq?: number;
  potentiometer?: number;
  rotary_potentiometer?: string;
  button_state?: number;
  timestamp?: number;
};

type MindwaveData = {
  attention?: number;
  meditation?: number;
  rawValue?: number;
  delta?: number;
  theta?: number;
  lowAlpha?: number;
  highAlpha?: number;
  lowBeta?: number;
  highBeta?: number;
  lowGamma?: number;
  midGamma?: number;
  poorSignal?: number;
  blinkStrength?: number;
  mood?: number;
};

class MusicGameVisualizationP5 {
  private p5: P5CanvasInstance;
  socket: any = null;
  noteBlocks: Array<any> = [];
  floatingEmotions: Array<any> = [];
  backgroundStars: Array<any> = [];
  clouds: Array<any> = [];
  noteCount = 10;
  noteBlockWidth = 80;
  noteBlockHeight = 50;
  noteBlockSpacing = 10;
  svgDuration = 4000;
  svgSize = 60;
  reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  readonly RECONNECT_INTERVAL = 3000;
  lastTriggerTime: Record<number, number> = {};
  readonly TRIGGER_COOLDOWN = 500;
  arduinoData = {
    distance: 0,
    scale: "",
    note: 0,
    frequency: 0,
    potentiometer: 0,
    rotary_potentiometer: "",
    button_state: 0,
    timestamp: 0,
  };
  mindwaveData: MindwaveData = {
    attention: 0,
    meditation: 0,
    rawValue: 0,
    delta: 0,
    theta: 0,
    lowAlpha: 0,
    highAlpha: 0,
    lowBeta: 0,
    highBeta: 0,
    lowGamma: 0,
    midGamma: 0,
    poorSignal: 0,
  };
  scaleFrequencies: Record<string, number[]> = {
    "C Major": [
      261.63, 293.66, 329.63, 349.23, 392.0, 440.0, 493.88, 523.25, 587.33,
      659.25,
    ],
    "G Major": [
      392.0, 440.0, 493.88, 523.25, 587.33, 659.25, 739.99, 783.99, 880.0,
      987.77,
    ],
    "D Major": [
      293.66, 329.63, 369.99, 392.0, 440.0, 493.88, 554.37, 587.33, 659.25,
      739.99,
    ],
    "E Minor": [
      329.63, 369.99, 392.0, 440.0, 493.88, 523.25, 587.33, 659.25, 739.99,
      783.99,
    ],
    "A Minor": [
      440.0, 493.88, 523.25, 587.33, 659.25, 698.46, 783.99, 880.0, 987.77,
      1046.5,
    ],
  };
  noteNames = ["do", "re", "mi", "fa", "sol", "la", "si", "do#", "re#", "mi#"];
  emotionPNGs: Record<number, string> = {
    0: "/assets/emotion/happy.png",
    1: "/assets/emotion/sad.png",
    2: "/assets/emotion/anger.png",
    3: "/assets/emotion/peace.png",
  };
  emotionNames: Record<number, string> = {
    0: "快乐",
    1: "悲伤",
    2: "愤怒",
    3: "平静",
  };
  noteBlockColor = [255, 255, 255];
  noteBlockActiveColor = [255, 255, 100];
  emotionImages: Record<number, P5Image | null> = {};
  emotionImagesLoaded = false;
  rainbowColors = [
    [255, 99, 132],
    [255, 159, 64],
    [255, 206, 86],
    [75, 192, 192],
    [54, 162, 235],
    [153, 102, 255],
  ];

  constructor(p5: P5CanvasInstance) {
    this.p5 = p5;
    this.init();
  }

  init() {
    this.setupWebSocket();
    this.createNoteBlocks();
    this.createBackgroundElements();
  }

  createNoteBlocks() {
    this.noteBlocks = [];

    const isMobile = window.innerWidth <= 768;
    const isLandscape = window.innerWidth > window.innerHeight;

    if (isMobile) {
      this.noteBlockWidth = isLandscape ? 60 : 70;
      this.noteBlockHeight = isLandscape ? 45 : 50;
      this.noteBlockSpacing = 0;
    } else {
      this.noteBlockWidth = 80;
      this.noteBlockHeight = 70;
      this.noteBlockSpacing = 0;
    }

    const containerHeight = window.innerHeight;
    const totalHeight =
      this.noteCount * this.noteBlockHeight +
      (this.noteCount - 1) * this.noteBlockSpacing;
    const startY = (containerHeight - totalHeight) / 2;
    const rightX = window.innerWidth - this.noteBlockWidth - 20;

    for (let i = 0; i < this.noteCount; i += 1) {
      const y =
        startY +
        (this.noteCount - 1 - i) *
          (this.noteBlockHeight + this.noteBlockSpacing);
      this.noteBlocks.push({
        x: rightX,
        y,
        width: this.noteBlockWidth,
        height: this.noteBlockHeight,
        noteName: this.noteNames[i],
        noteIndex: i,
        active: false,
        activationTime: 0,
        glow: 0,
      });
    }
  }

  createBackgroundElements() {
    this.backgroundStars = [];
    for (let i = 0; i < 20; i += 1) {
      this.backgroundStars.push({
        x: this.p5.random(-400, 400),
        y: this.p5.random(-300, 300),
        size: this.p5.random(2, 6),
        twinkle: this.p5.random(0, this.p5.TWO_PI),
        speed: this.p5.random(0.02, 0.05),
      });
    }
  }

  mapFrequencyToNote(frequency: number, currentScale: string) {
    const scaleFreqs = this.scaleFrequencies[currentScale];
    if (!scaleFreqs) return 0;

    let minDiff = Infinity;
    let noteIndex = 0;

    for (let i = 0; i < scaleFreqs.length; i += 1) {
      const diff = Math.abs(frequency - scaleFreqs[i]);
      if (diff < minDiff) {
        minDiff = diff;
        noteIndex = i;
      }
    }

    return noteIndex;
  }

  createFloatingEmotion(noteIndex: number, frequency: number) {
    if (noteIndex < 0 || noteIndex >= this.noteBlocks.length) return;

    const currentTime = this.p5.millis();
    const lastTime = this.lastTriggerTime[noteIndex] || 0;
    if (currentTime - lastTime < this.TRIGGER_COOLDOWN) {
      return;
    }
    this.lastTriggerTime[noteIndex] = currentTime;

    const noteBlock = this.noteBlocks[noteIndex];
    const currentEmotion = this.mindwaveData.mood || 0;
    const sizeScale = this.p5.map(
      this.p5.constrain(frequency, 200, 1800),
      200,
      1800,
      0.8,
      1.3
    );
    const size = this.svgSize * sizeScale;

    const floatingEmotion = {
      noteIndex,
      x: noteBlock.x + noteBlock.width / 2,
      y: noteBlock.y + noteBlock.height / 2,
      size,
      frequency,
      startTime: this.p5.millis(),
      targetX: -size,
      rotation: 0,
      rotationSpeed: this.p5.random(-0.02, 0.02),
      active: true,
      emotion: currentEmotion,
      waveAmplitude: 30,
      waveFrequency: 0.01,
      initialY: noteBlock.y + noteBlock.height / 2,
      wavePhase: 0,
    };

    this.floatingEmotions.push(floatingEmotion);

    noteBlock.active = true;
    noteBlock.activationTime = this.p5.millis();
    noteBlock.glow = 255;
  }

  drawNoteBlocks() {
    for (let i = 0; i < this.noteBlocks.length; i += 1) {
      const block = this.noteBlocks[i];

      if (block.glow > 0) {
        block.glow *= 0.95;
      }

      let scaleEffect = 1.0;
      let yOffset = 0;
      if (block.active) {
        const elapsed = this.p5.millis() - block.activationTime;
        if (elapsed < 300) {
          const progress = elapsed / 300;
          yOffset = this.p5.sin(progress * this.p5.PI) * 2;
          scaleEffect = 1.0 + this.p5.sin(progress * this.p5.PI) * 0.03;
        } else {
          block.active = false;
        }
      }

      this.p5.push();
      this.p5.translate(
        block.x + block.width / 2,
        block.y + block.height / 2 + yOffset
      );
      this.p5.scale(scaleEffect);

      if (block.active) {
        this.p5.fill(255, 255, 255, 100);
      } else {
        this.p5.fill(255, 255, 255, 100);
      }
      this.p5.stroke(255, 255, 255, 100);
      this.p5.strokeWeight(2);
      this.p5.rect(
        -block.width / 2,
        -block.height / 2,
        block.width,
        block.height,
        8
      );

      if (block.glow > 0) {
        const currentEmotion = this.mindwaveData.mood || 0;
        let glowColor: number[];

        switch (currentEmotion) {
          case 0:
            glowColor = [252, 198, 143];
            break;
          case 1:
            glowColor = [206, 233, 245];
            break;
          case 2:
            glowColor = [253, 165, 152];
            break;
          case 3:
            glowColor = [225, 214, 245];
            break;
          default:
            glowColor = [255, 255, 100];
        }

        const context = this.p5.drawingContext as CanvasRenderingContext2D;
        context.shadowColor = `rgba(${glowColor[0]}, ${glowColor[1]}, ${
          glowColor[2]
        }, ${block.glow / 255})`;
        context.shadowBlur = 15;
        this.p5.fill(glowColor[0], glowColor[1], glowColor[2], block.glow);
        this.p5.stroke(glowColor[0], glowColor[1], glowColor[2], block.glow);
        this.p5.strokeWeight(4);
        this.p5.rect(
          -block.width / 2,
          -block.height / 2,
          block.width,
          block.height,
          8
        );
        context.shadowBlur = 0;
      }

      this.p5.fill(0, 0, 0);
      this.p5.noStroke();
      this.p5.textAlign(this.p5.CENTER, this.p5.CENTER);
      this.p5.textSize(14);
      this.p5.textStyle(this.p5.BOLD);
      this.p5.text(block.noteName.toUpperCase(), 0, 0);

      this.p5.pop();
    }
  }

  updateFloatingEmotions() {
    for (let i = this.floatingEmotions.length - 1; i >= 0; i -= 1) {
      const emotion = this.floatingEmotions[i];
      if (!emotion.active) {
        this.floatingEmotions.splice(i, 1);
        continue;
      }

      const elapsed = this.p5.millis() - emotion.startTime;
      const progress = elapsed / this.svgDuration;

      if (progress >= 1.0 || emotion.x <= emotion.targetX) {
        emotion.active = false;
        this.floatingEmotions.splice(i, 1);
        continue;
      }

      const startX =
        this.noteBlocks[emotion.noteIndex].x +
        this.noteBlocks[emotion.noteIndex].width / 2;
      emotion.x = this.p5.lerp(startX, emotion.targetX, progress);

      const waveOffset =
        this.p5.sin(emotion.x * emotion.waveFrequency) * emotion.waveAmplitude;
      emotion.y = emotion.initialY + waveOffset;

      emotion.rotation += emotion.rotationSpeed;

      emotion.y = this.p5.constrain(
        emotion.y,
        emotion.size / 2,
        this.p5.height - emotion.size / 2
      );
    }
  }

  drawFloatingEmotions() {
    for (const emotion of this.floatingEmotions) {
      if (!emotion.active) continue;

      this.p5.push();
      this.p5.translate(emotion.x, emotion.y);
      this.p5.rotate(emotion.rotation);

      const imageToDraw = this.emotionImages[emotion.emotion];

      if (
        this.emotionImagesLoaded &&
        imageToDraw &&
        typeof imageToDraw === "object" &&
        imageToDraw.width > 0
      ) {
        try {
          this.p5.imageMode(this.p5.CENTER);
          this.p5.image(imageToDraw, 0, 0, emotion.size, emotion.size);
        } catch (error) {
          console.error("绘制情绪图像时出错:", error);
          this.drawFallbackEmotion(emotion);
        }
      } else {
        this.drawFallbackEmotion(emotion);
      }

      this.p5.pop();
    }
  }

  drawFallbackEmotion(emotion: any) {
    this.p5.fill(255, 255, 255, 200);
    this.p5.stroke(100);
    this.p5.strokeWeight(2);
    const symbolSize = emotion.size;
    switch (emotion.emotion) {
      case 0:
        this.p5.ellipse(0, 0, symbolSize);
        this.p5.fill(0);
        this.p5.noStroke();
        this.p5.ellipse(
          -symbolSize * 0.15,
          -symbolSize * 0.1,
          symbolSize * 0.08
        );
        this.p5.ellipse(
          symbolSize * 0.15,
          -symbolSize * 0.1,
          symbolSize * 0.08
        );
        this.p5.stroke(0);
        this.p5.strokeWeight(2);
        this.p5.noFill();
        this.p5.arc(
          0,
          symbolSize * 0.05,
          symbolSize * 0.3,
          symbolSize * 0.2,
          0,
          this.p5.PI
        );
        break;
      case 1:
        this.p5.ellipse(0, 0, symbolSize);
        this.p5.fill(0);
        this.p5.noStroke();
        this.p5.ellipse(
          -symbolSize * 0.15,
          -symbolSize * 0.1,
          symbolSize * 0.08
        );
        this.p5.ellipse(
          symbolSize * 0.15,
          -symbolSize * 0.1,
          symbolSize * 0.08
        );
        this.p5.stroke(0);
        this.p5.strokeWeight(2);
        this.p5.noFill();
        this.p5.arc(
          0,
          symbolSize * 0.15,
          symbolSize * 0.3,
          symbolSize * 0.2,
          this.p5.PI,
          this.p5.TWO_PI
        );
        break;
      case 2:
        this.p5.fill(255, 100, 100);
        this.p5.ellipse(0, 0, symbolSize);
        this.p5.fill(0);
        this.p5.noStroke();
        this.p5.rect(
          -symbolSize * 0.2,
          -symbolSize * 0.05,
          symbolSize * 0.4,
          symbolSize * 0.1
        );
        this.p5.rect(
          -symbolSize * 0.05,
          -symbolSize * 0.2,
          symbolSize * 0.1,
          symbolSize * 0.4
        );
        break;
      case 3:
        this.p5.fill(150, 255, 150);
        this.p5.ellipse(0, 0, symbolSize);
        this.p5.fill(0);
        this.p5.noStroke();
        this.p5.ellipse(
          -symbolSize * 0.15,
          -symbolSize * 0.1,
          symbolSize * 0.08
        );
        this.p5.ellipse(
          symbolSize * 0.15,
          -symbolSize * 0.1,
          symbolSize * 0.08
        );
        this.p5.ellipse(0, symbolSize * 0.05, symbolSize * 0.15, symbolSize * 0.08);
        break;
      default:
        break;
    }
  }

  drawBackground() {
    // 背景绘制目前已被注释，保留接口以便后续恢复
  }

  processArduinoData(data: ArduinoData) {
    this.arduinoData = { ...this.arduinoData, ...data };

    if (data.freq && data.freq > 100 && data.scale && data.distance! < 50) {
      const noteIndex = this.mapFrequencyToNote(data.freq, data.scale);
      this.createFloatingEmotion(noteIndex, data.freq);
    }
  }

  setupWebSocket() {
    const hostname = window.location.hostname;
    const socketUrl = `http://${hostname}:5500`;

    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }

    if (this.socket) {
      this.socket.disconnect();
    }

    if (!window.io) {
      console.warn("Socket.IO 未加载，跳过连接");
      return;
    }

    this.socket = window.io(socketUrl, {
      transports: ["websocket", "polling"],
      autoConnect: true,
      reconnection: true,
      reconnectionAttempts: 5,
      reconnectionDelay: 3000,
    });

    this.socket.on("connect", () => {
      const statusElement = document.getElementById("status");
      if (statusElement) {
        statusElement.textContent = "已连接!";
        statusElement.style.color = "lime";
      }
    });

    this.socket.on("message", (data: ArduinoData & MindwaveData & any) => {
      try {
        if (data.message && data.message === "index to the WebSocket server!") {
          return;
        }

        if (data.distance !== undefined) {
          this.arduinoData.distance = data.distance;
        }
        if (data.scale !== undefined) {
          this.arduinoData.scale = data.scale;
        }
        if (data.note !== undefined) {
          this.arduinoData.note = data.note;
        }
        if (data.freq !== undefined) {
          this.arduinoData.frequency = data.freq;
        }
        if (data.potentiometer !== undefined) {
          this.arduinoData.potentiometer = data.potentiometer;
        }
        if (data.rotary_potentiometer !== undefined) {
          this.arduinoData.rotary_potentiometer = data.rotary_potentiometer;
        }
        if (data.button_state !== undefined) {
          this.arduinoData.button_state = data.button_state;
        }
        if (data.timestamp !== undefined) {
          this.arduinoData.timestamp = data.timestamp;
        }

        if (data.attention !== undefined) {
          this.mindwaveData.attention = data.attention;
        }
        if (data.meditation !== undefined) {
          this.mindwaveData.meditation = data.meditation;
        }
        if (data.rawValue !== undefined) {
          this.mindwaveData.rawValue = data.rawValue;
        }
        if (data.delta !== undefined) {
          this.mindwaveData.delta = data.delta;
        }
        if (data.theta !== undefined) {
          this.mindwaveData.theta = data.theta;
        }
        if (data.lowAlpha !== undefined) {
          this.mindwaveData.lowAlpha = data.lowAlpha;
        }
        if (data.highAlpha !== undefined) {
          this.mindwaveData.highAlpha = data.highAlpha;
        }
        if (data.lowBeta !== undefined) {
          this.mindwaveData.lowBeta = data.lowBeta;
        }
        if (data.highBeta !== undefined) {
          this.mindwaveData.highBeta = data.highBeta;
        }
        if (data.lowGamma !== undefined) {
          this.mindwaveData.lowGamma = data.lowGamma;
        }
        if (data.midGamma !== undefined) {
          this.mindwaveData.midGamma = data.midGamma;
        }
        if (data.poorSignal !== undefined) {
          this.mindwaveData.poorSignal = data.poorSignal;
        }
        if (data.blinkStrength !== undefined) {
          this.mindwaveData.blinkStrength = data.blinkStrength;
        }
        if (data.mood !== undefined) {
          this.mindwaveData.mood = data.mood;
        }
        if (data.mood === undefined) {
          this.mindwaveData.mood = 0;
        }

        const emotionElement = document.getElementById("mobile-emotion-data");
        if (emotionElement && this.mindwaveData.mood !== undefined) {
          const emotionName =
            this.emotionNames[this.mindwaveData.mood] || "平静";
          emotionElement.textContent = `心情:${emotionName}`;
        }

        if (data.freq && data.freq > 100 && data.scale) {
          this.processArduinoData(data);
        }
      } catch (error) {
        console.error("解析数据错误:", error);
      }
    });

    this.socket.on("disconnect", (reason: string) => {
      const statusElement = document.getElementById("status");
      if (statusElement) {
        statusElement.textContent = `连接断开: ${reason}`;
        statusElement.style.color = "red";
      }
    });

    this.socket.on("reconnect", (attemptNumber: number) => {
      const statusElement = document.getElementById("status");
      if (statusElement) {
        statusElement.textContent = "重连成功!";
        statusElement.style.color = "lime";
      }
      console.log(`重连成功: ${attemptNumber}`);
    });

    this.socket.on("reconnect_failed", () => {
      const statusElement = document.getElementById("status");
      if (statusElement) {
        statusElement.textContent = "重连失败，请刷新页面";
        statusElement.style.color = "red";
      }
    });

    this.socket.on("connect_error", (error: Error) => {
      const statusElement = document.getElementById("status");
      if (statusElement) {
        statusElement.textContent = `Socket.IO错误,正在重试...`;
        statusElement.style.color = "red";
      }
      console.error("Socket.IO错误:", error.message);
    });

    this.socket.on("filename_confirmation", (data: any) => {
      console.log("收到文件名确认:", data);
    });

    this.socket.on("song_name_confirmation", (data: any) => {
      console.log("收到歌曲名称确认:", data);
    });

    this.socket.on("error", (data: any) => {
      console.error("收到错误消息:", data.message);
    });

    this.socket.on("recording_state_confirmation", (data: any) => {
      console.log("收到录制状态确认:", data);
    });
  }

  reset() {
    this.floatingEmotions = [];
    for (const block of this.noteBlocks) {
      block.active = false;
      block.glow = 0;
    }
  }

  destroy() {
    if (this.socket) {
      this.socket.disconnect();
    }
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
    }
  }
}

const loadImageAsync = (p5: P5CanvasInstance, path: string) =>
  new Promise<P5Image>((resolve, reject) => {
    p5.loadImage(path, resolve, () =>
      reject(new Error(`Failed to load image: ${path}`))
    );
  });

export const musicGameSketch: Sketch = (p5) => {
  let musicGame: MusicGameVisualizationP5 | null = null;
  let emotionImages: Record<number, P5Image | null> = {};
  let imagesLoaded = false;
  const originalRemove = p5.remove.bind(p5);

  const loadEmotionImagesManually = async () => {
    const emotions = ["happy", "sad", "anger", "peace"];
    for (let index = 0; index < emotions.length; index += 1) {
      const emotion = emotions[index];
      try {
        emotionImages[index] = await loadImageAsync(
          p5,
          `/assets/emotion/${emotion}.png`
        );
      } catch (error) {
        console.error(`情绪图像 ${emotion} 加载失败:`, error);
        emotionImages[index] = null;
      }
    }
    imagesLoaded = true;
  };

  p5.setup = async () => {
    p5.createCanvas(p5.windowWidth, p5.windowHeight);
    await loadEmotionImagesManually();

    musicGame = new MusicGameVisualizationP5(p5);
    musicGame.emotionImages = emotionImages;
    musicGame.emotionImagesLoaded = imagesLoaded;
    window.musicGame = musicGame;
  };

  p5.draw = () => {
    p5.clear();

    p5.push();
    p5.translate(p5.width / 2, p5.height / 2);
    musicGame?.drawBackground();
    p5.pop();

    musicGame?.updateFloatingEmotions();
    musicGame?.drawFloatingEmotions();
    musicGame?.drawNoteBlocks();
  };

  p5.windowResized = () => {
    p5.resizeCanvas(p5.windowWidth, p5.windowHeight);
    musicGame?.createNoteBlocks();
  };

  p5.remove = () => {
    if (musicGame) {
      musicGame.destroy();
    }
    originalRemove();
  };
};
