export class BackgroundEnhancer {
  private body: HTMLBodyElement;
  private bgContainer?: HTMLDivElement;
  private time = 0;
  private isAnimating = true;
  private animationSpeed = 0.001;
  private colorPoints = [
    { x: 20, y: 30, color: "rgba(255, 182, 193, 0.8)", size: 150 },
    { x: 80, y: 20, color: "rgba(173, 216, 230, 0.8)", size: 140 },
    { x: 50, y: 80, color: "rgba(255, 250, 205, 0.8)", size: 160 },
  ];

  private handleMouseMove?: (event: MouseEvent) => void;
  private handleResize?: () => void;
  private handleVisibility?: () => void;

  constructor() {
    this.body = document.body;
    this.init();
  }

  private init() {
    this.createDynamicBackground();
    this.startAnimation();
    this.addInteractivity();
  }

  private createDynamicBackground() {
    const bgContainer = document.createElement("div");
    bgContainer.className = "dynamic-bg-container";
    bgContainer.style.cssText = `
      position: fixed;
      top: 0;
      left: 0;
      width: 100%;
      height: 100%;
      z-index: -2;
      pointer-events: none;
      will-change: transform;
    `;

    this.colorPoints.forEach((point, index) => {
      const layer = document.createElement("div");
      layer.className = `color-layer-${index}`;
      layer.style.cssText = `
        position: absolute;
        width: ${point.size}%;
        height: ${point.size}%;
        background: radial-gradient(ellipse, ${point.color} 0%, transparent 70%);
        left: ${point.x}%;
        top: ${point.y}%;
        transform: translate(-50%, -50%);
        will-change: transform;
        filter: blur(0.5px);
      `;
      bgContainer.appendChild(layer);
    });

    document.body.appendChild(bgContainer);
    this.bgContainer = bgContainer;
  }

  private startAnimation() {
    let lastTime = 0;
    const targetFPS = 30;
    const frameInterval = 1000 / targetFPS;

    const animate = (currentTime: number) => {
      if (!this.isAnimating || !this.bgContainer) return;

      if (currentTime - lastTime >= frameInterval) {
        this.time += this.animationSpeed;

        this.colorPoints.forEach((point, index) => {
          const layer = this.bgContainer?.querySelector(
            `.color-layer-${index}`
          ) as HTMLElement | null;
          if (!layer) return;

          const offsetX = Math.sin(this.time + index * 2) * 2;
          const offsetY = Math.cos(this.time * 0.8 + index * 1.5) * 1.5;
          const scale = 1 + Math.sin(this.time * 0.3 + index) * 0.05;
          const translateX = point.x + offsetX;
          const translateY = point.y + offsetY;

          layer.style.transform = `translate(calc(-50% + ${
            translateX - point.x
          }%), calc(-50% + ${translateY - point.y}%)) scale(${scale})`;
        });

        lastTime = currentTime;
      }

      requestAnimationFrame(animate);
    };

    requestAnimationFrame(animate);
  }

  private addInteractivity() {
    let lastMouseUpdate = 0;

    this.handleMouseMove = (event) => {
      const now = Date.now();
      if (now - lastMouseUpdate < 50) return;

      const mouseX = (event.clientX / window.innerWidth) * 100;
      const mouseY = (event.clientY / window.innerHeight) * 100;

      this.colorPoints.forEach((point, index) => {
        const layer = this.bgContainer?.querySelector(
          `.color-layer-${index}`
        ) as HTMLElement | null;
        if (!layer) return;

        const distanceX = (mouseX - point.x) * 0.01;
        const distanceY = (mouseY - point.y) * 0.01;
        layer.style.setProperty("--mouse-offset-x", `${distanceX}px`);
        layer.style.setProperty("--mouse-offset-y", `${distanceY}px`);
      });

      lastMouseUpdate = now;
    };

    this.handleResize = () => {
      const aspectRatio = window.innerWidth / window.innerHeight;
      this.colorPoints.forEach((point, index) => {
        const layer = this.bgContainer?.querySelector(
          `.color-layer-${index}`
        ) as HTMLElement | null;
        if (!layer) return;
        const adjustedSize = point.size * (aspectRatio > 1 ? 1.1 : 0.9);
        layer.style.width = `${adjustedSize}%`;
        layer.style.height = `${adjustedSize}%`;
      });
    };

    this.handleVisibility = () => {
      this.isAnimating = !document.hidden;
      if (this.isAnimating) {
        this.startAnimation();
      }
    };

    document.addEventListener("mousemove", this.handleMouseMove);
    window.addEventListener("resize", this.handleResize);
    document.addEventListener("visibilitychange", this.handleVisibility);
  }

  destroy() {
    this.isAnimating = false;
    if (this.bgContainer) {
      this.bgContainer.remove();
    }
    if (this.handleMouseMove) {
      document.removeEventListener("mousemove", this.handleMouseMove);
    }
    if (this.handleResize) {
      window.removeEventListener("resize", this.handleResize);
    }
    if (this.handleVisibility) {
      document.removeEventListener("visibilitychange", this.handleVisibility);
    }
  }
}
