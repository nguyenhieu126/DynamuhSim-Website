import React, { useState } from "react";
import { Image } from "react-native";
import { useRobot } from "../../contexts/RobotContext";
import { api } from "../../services/apiClient";
import { Label, SectionCard, Segments } from "../common/UI";

export function CameraPanel() {
  const { snapshot } = useRobot();
  const [mode, setMode] = useState("RGB");
  const [failed, setFailed] = useState<string | null>(null);
  const channel = mode === "RGB" ? "rgb" : "depth";
  const camera = snapshot?.telemetry?.camera;
  const token = api.getToken();
  const frame = channel === "rgb" ? camera?.rgbUrl : camera?.depthUrl;
  const uri = camera?.[channel] && frame && token
    ? api.baseUrl + "/api/camera/" + channel + "?frame=" + encodeURIComponent(frame)
    : null;
  return <SectionCard title="Live Camera" icon="camera-outline">
    <Segments options={["RGB", "Depth"]} value={mode} onChange={setMode} />
    {uri && uri !== failed ? <Image
      source={{ uri, headers: { Authorization: "Bearer " + token, "X-PBL6-Client": "native" } }}
      style={{ width: "100%", aspectRatio: 16 / 9, marginTop: 10 }}
      resizeMode="contain"
      accessibilityLabel={mode + " camera frame"}
      onError={() => setFailed(uri)}
    /> : <Label muted>Camera unavailable.</Label>}
  </SectionCard>;
}
