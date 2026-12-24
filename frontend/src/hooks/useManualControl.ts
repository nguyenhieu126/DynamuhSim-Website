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
  const { owner, controlState, link, move, stopMove, requestStop, snapshot, canOperate } = useRobot();
  const [active, setActive] = useState<Direction | null>(null);
  const held = useRef<Direction | null>(null);
  const moveRef = useRef(move);
  moveRef.current = move;
  const enabled = canOperate && owner === "manual" && controlState === "active" &&
    (link === "CONNECTED" || link === "DEGRADED") &&
    snapshot?.status.controlVerified === true && snapshot.status.ownership === "manual";
  const stopRef = useRef(requestStop);
  stopRef.current = requestStop;
  const drivingRef = useRef(false);
  drivingRef.current = owner === "manual";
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
        vx: (x * liveVx * speed) / 100,
        vy: (y * liveVy * speed) / 100,
        wz: (z * liveWz * speed) / 100,
      });
    },
    [speed, liveVx, liveVy, liveWz, enabled],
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
      ((target.tagName === "INPUT" && (target as HTMLInputElement).type !== "range") ||
        ["SELECT", "TEXTAREA"].includes(target.tagName) ||
        target.isContentEditable);
    const down = (event: KeyboardEvent) => {
      if (
        editable(event.target) ||
        event.ctrlKey ||
        event.metaKey ||
        event.altKey
      )
        return;
      if (event.key === " " && drivingRef.current) {
        // Before any focused button sees it: Space always means STOP while driving.
        event.preventDefault();
        event.stopPropagation();
        if (!event.repeat) void stopRef.current();
        return;
      }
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
    document.addEventListener("keydown", down, true);
    document.addEventListener("keyup", up);
    window.addEventListener("blur", release);
    document.addEventListener("visibilitychange", hidden);
    window.addEventListener("pointerup", pointerReleased);
    window.addEventListener("pointercancel", pointerReleased);
    return () => {
      document.removeEventListener("keydown", down, true);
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
