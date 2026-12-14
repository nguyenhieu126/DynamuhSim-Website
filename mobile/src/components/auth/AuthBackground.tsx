import React from "react";
import { StyleSheet, View } from "react-native";
import Svg, { Defs, LinearGradient, Path, RadialGradient, Rect, Stop } from "react-native-svg";
import { useTheme } from "../../contexts/ThemeContext";

const gridRows = [622, 643, 670, 705, 750, 808, 880];

export function AuthBackground() {
  const { colors, isDark } = useTheme();
  const light = !isDark;
  return (
    <View pointerEvents="none" accessible={false} importantForAccessibility="no-hide-descendants" style={StyleSheet.absoluteFill}>
      <Svg width="100%" height="100%" viewBox="0 0 420 900" preserveAspectRatio="xMidYMid slice">
        <Defs>
          <LinearGradient id="auth-base" x1="0%" y1="0%" x2="85%" y2="100%">
            <Stop offset="0%" stopColor={light ? "#f4f8ff" : "#011124"} />
            <Stop offset="65%" stopColor={light ? "#ddedff" : "#021b40"} />
            <Stop offset="100%" stopColor={light ? "#edf1ff" : "#001126"} />
          </LinearGradient>
          <RadialGradient id="auth-halo" cx="52%" cy="66%" rx="61%" ry="44%">
            <Stop offset="0%" stopColor={light ? "#85ccff" : "#006ac2"} stopOpacity={light ? 0.5 : 0.48} />
            <Stop offset="100%" stopColor="#1769e0" stopOpacity={0} />
          </RadialGradient>
        </Defs>
        <Rect width={420} height={900} fill="url(#auth-base)" />
        <Rect width={420} height={900} fill="url(#auth-halo)" />
        <Path
          d={gridRows.map(y => `M0 ${y}H420`).join(" ") +
            Array.from({ length: 13 }, (_, i) => ` M210 606L${i * 66 - 186} 900`).join("")}
          fill="none" stroke={light ? "#2080d3" : "#20a4ff"} strokeOpacity={light ? 0.18 : 0.3}
        />
        <Path d="M0 53H45L69 29H127M0 72H58L83 47H109M420 831H369L340 860H289M420 850H383L353 880H321"
          fill="none" stroke={colors.cyan} strokeWidth={1.5} strokeOpacity={0.55} />
      </Svg>
    </View>
  );
}
