import { useEffect } from "react";

export function useTitle(title: string) {
  useEffect(() => {
    document.title = `${title} · AstroAlert`;
    return () => {
      document.title = "AstroAlert";
    };
  }, [title]);
}
