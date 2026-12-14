import React, { useMemo } from "react";
import Svg, { Path, Rect } from "react-native-svg";
import { useRobot } from "../../contexts/RobotContext";
import { useTheme } from "../../contexts/ThemeContext";
import { Label } from "../common/UI";

export function MapPanel() {
  const map = useRobot().snapshot?.telemetry?.map;
  const { colors } = useTheme();
  const paths = useMemo(() => {
    if (!map || map.cells.length !== map.width * map.height) return null;
    const occupied: string[] = [], free: string[] = [];
    for (let row = 0; row < map.height; row++) {
      for (let col = 0; col < map.width;) {
        const start = col;
        const value = map.cells[row * map.width + col++];
        while (col < map.width && map.cells[row * map.width + col] === value) col++;
        if (value < 0) continue;
        const run = col - start;
        (value >= 50 ? occupied : free).push(`M${start} ${map.height - 1 - row}h${run}v1h-${run}z`);
      }
    }
    return { occupied: occupied.join(""), free: free.join("") };
  }, [map]);
  if (!map || !paths) return <Label muted>SLAM map unavailable.</Label>;
  return <Svg width="100%" height={220} viewBox={`0 0 ${map.width} ${map.height}`} accessibilityLabel="Live SLAM occupancy grid">
    <Rect width={map.width} height={map.height} fill={colors.muted} />
    <Path d={paths.free} fill={colors.background} />
    <Path d={paths.occupied} fill={colors.text} />
  </Svg>;
}
