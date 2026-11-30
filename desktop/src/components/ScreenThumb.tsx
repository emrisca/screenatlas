import { useEffect } from "react";

interface ScreenThumbProps {
  id: number;
  label: string;
  cache: Record<number, string>;
  onLoad: (id: number) => void;
}

export function ScreenThumb({ id, label, cache, onLoad }: ScreenThumbProps) {
  useEffect(() => {
    if (!cache[id]) {
      onLoad(id);
    }
  }, [id, cache, onLoad]);

  if (!cache[id]) {
    return <div className="thumb-placeholder">#{id}</div>;
  }

  return <img src={cache[id]} alt={label} className="thumb-img" draggable={false} />;
}
