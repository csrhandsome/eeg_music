import LiquidGlass from "liquid-glass-react";
import type { CSSProperties, ReactNode } from "react";

type GlassSurfaceProps = {
  children?: ReactNode;
  className?: string;
  padding?: string;
  style?: CSSProperties;
  onClick?: () => void;
  cornerRadius?: number;
  displacementScale?: number;
  blurAmount?: number;
  saturation?: number;
  aberrationIntensity?: number;
  elasticity?: number;
  overLight?: boolean;
  mode?: "standard" | "polar" | "prominent" | "shader";
};

const GlassSurface = ({
  children,
  className,
  padding = "0px",
  style,
  onClick,
  cornerRadius = 12,
  displacementScale = 56,
  blurAmount = 0.12,
  saturation = 120,
  aberrationIntensity = 1.5,
  elasticity = 0,
  overLight = false,
  mode = "standard",
}: GlassSurfaceProps) => {
  return (
    <LiquidGlass
      className={className}
      padding={padding}
      style={style}
      onClick={onClick}
      cornerRadius={cornerRadius}
      displacementScale={displacementScale}
      blurAmount={blurAmount}
      saturation={saturation}
      aberrationIntensity={aberrationIntensity}
      elasticity={elasticity}
      overLight={overLight}
      mode={mode}
    >
      {children}
    </LiquidGlass>
  );
};

export default GlassSurface;
