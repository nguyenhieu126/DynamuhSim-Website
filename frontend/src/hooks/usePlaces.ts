import { useCallback, useEffect, useState } from "react";
import { placesApi, type StoredPlace } from "../services/places";

/** Saved places shared by everybody on this server; read again whenever the window is used again. */
export function usePlaces() {
  const [places, setPlaces] = useState<StoredPlace[]>([]);
  const [error, setError] = useState("");
  const reload = useCallback(async () => {
    try {
      setPlaces(await placesApi.list());
      setError("");
    } catch (problem) {
      setError(problem instanceof TypeError || (problem instanceof DOMException) ? "Chưa tải được điểm đã lưu." : (problem as Error).message);
    }
  }, []);
  useEffect(() => {
    void reload();
    const refresh = () => void reload();
    window.addEventListener("focus", refresh);
    return () => window.removeEventListener("focus", refresh);
  }, [reload]);
  return { places, error, reload };
}
