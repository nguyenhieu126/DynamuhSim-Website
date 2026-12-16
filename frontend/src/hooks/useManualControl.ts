import { useCallback, useEffect, useRef, useState } from "react";
import { useRobot } from "../contexts/RobotContext";
export const directions = {
  w: [1, 0, 0],
  s: [-1, 0, 0],
  a: [0, 1, 0],
  d: [0, -1, 0],
  q: [0, 0, 1],
  e: [0, 0, -1],
} as const;
export type Direction = keyof typeof directions;
export function useManualControl(speed: number) {
  const { mode, owner, move, stopMove, authenticated, snapshot, canOperate, selectedDriveMode } = useRobot();
  const [active, setActive] = useState<Direction | null>(null);
  const held = useRef<Direction | null>(null);
  const moveRef = useRef(move);
  moveRef.current = move;
  const enabled = canOperate && selectedDriveMode === "manual" && owner === "manual" && (mode === "demo" ||
    (authenticated && snapshot?.status.controlVerified === true && snapshot.status.ownership === "manual"));
  const repeatTimer = useRef<number | undefined>(undefined);
  const keyUpTimer = useRef<number | undefined>(undefined);
  const clearRepeat = useCallback(() => {
    if (repeatTimer.current !== undefined) {
      window.clearInterval(repeatTimer.current);
      repeatTimer.current = undefined;
    }
  }, []);
  const clearKeyUp = useCallback(() => {
    if (keyUpTimer.current !== undefined) {
      window.clearTimeout(keyUpTimer.current);
      keyUpTimer.current = undefined;
    }
  }, []);
  const release = useCallback(() => {
    clearRepeat();
    clearKeyUp();
    if (held.current === null) return;
    held.current = null;
    setActive(null);
    stopMove();
  }, [clearRepeat, clearKeyUp, stopMove]);
  const liveVx = snapshot?.control?.limits?.[0] ?? 0;
  const liveVy = snapshot?.control?.limits?.[1] ?? 0;
  const liveWz = snapshot?.control?.limits?.[2] ?? 0;
  const sendVelocity = useCallback(
    (key: Direction) => {
      if (!enabled) return;
      const [x, y, z] = directions[key];
      moveRef.current({
        vx: (x * (mode === "demo" ? 0.8 : liveVx) * speed) / 100,
        vy: (y * (mode === "demo" ? 0.8 : liveVy) * speed) / 100,
        wz: (z * (mode === "demo" ? 1 : liveWz) * speed) / 100,
      });
    },
    [speed, mode, liveVx, liveVy, liveWz, enabled],
  );
  const sendRef = useRef(sendVelocity);
  sendRef.current = sendVelocity;
  const press = useCallback(
    (key: Direction) => {
      if (!enabled) return;
      clearKeyUp();
      if (held.current === key) return;
      clearRepeat();
      held.current = key;
      setActive(key);
      sendRef.current(key);
      repeatTimer.current = window.setInterval(() => {
        if (held.current) sendRef.current(held.current);
      }, 45);
    },
    [enabled, clearRepeat, clearKeyUp],
  );
  const pressRef = useRef(press);
  pressRef.current = press;
  useEffect(() => {
    const editable = (target: EventTarget | null) =>
      target instanceof HTMLElement &&
      (["INPUT", "SELECT", "TEXTAREA"].includes(target.tagName) ||
        target.isContentEditable);
    const down = (event: KeyboardEvent) => {
      if (
        editable(event.target) ||
        event.ctrlKey ||
        event.metaKey ||
        event.altKey
      )
        return;
      const key = event.key.toLowerCase();
      if (key in directions) {
        event.preventDefault();
        if (event.repeat) {
          if (key === held.current) clearKeyUp();
          return;
        }
        pressRef.current(key as Direction);
      }
    };
    const up = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() === held.current) {
        clearKeyUp();
        keyUpTimer.current = window.setTimeout(release, 40);
      }
    };
    const hidden = () => {
      if (document.hidden) release();
    };
    const pointerReleased = () => {
      if (held.current !== null) release();
    };
    document.addEventListener("keydown", down);
    document.addEventListener("keyup", up);
    window.addEventListener("blur", release);
    document.addEventListener("visibilitychange", hidden);
    window.addEventListener("pointerup", pointerReleased);
    window.addEventListener("pointercancel", pointerReleased);
    return () => {
      document.removeEventListener("keydown", down);
      document.removeEventListener("keyup", up);
      window.removeEventListener("blur", release);
      document.removeEventListener("visibilitychange", hidden);
      window.removeEventListener("pointerup", pointerReleased);
      window.removeEventListener("pointercancel", pointerReleased);
      release();
    };
  }, [release]);
  useEffect(() => {
    if (!enabled) release();
  }, [enabled, release]);
  return {
    active,
    press,
    release,
    enabled,
  };
}
