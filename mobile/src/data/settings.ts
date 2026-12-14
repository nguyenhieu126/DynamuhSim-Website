export const defaultSettings = {
  robotName: "PBL6-Robot01",
  language: "English",
  backendUrl: "",
  maxSpeed: 0.8,
  maxAcceleration: 1.5,
  wheelRadius: 0.048,
  robotLength: 0.32,
  robotWidth: 0.3,
  aiModel: "YOLOv8 (Human Detection)",
  confidence: 0.5,
  tracking: true,
  prediction: true,
  commandTimeout: 0.5,
  watchdogTimeout: 1,
  autoStop: true,
};
export type LocalSettings = typeof defaultSettings;
