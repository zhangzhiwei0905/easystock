import { createContext, useContext, useState, useCallback, type ReactNode } from "react";

export type Theme = "dark" | "light";

const KEY = "astock_theme";

function initial(): Theme {
  const t = localStorage.getItem(KEY);
  return t === "dark" ? "dark" : "light";
}

const ThemeCtx = createContext<{ theme: Theme; toggle: () => void }>({
  theme: "dark",
  toggle: () => {},
});

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setTheme] = useState<Theme>(initial);

  // 同步写入 DOM 属性（在 render 阶段即生效，保证图表等读到的颜色与当前主题一致）
  if (typeof document !== "undefined") {
    document.documentElement.setAttribute("data-theme", theme);
  }

  const toggle = useCallback(() => {
    setTheme((t) => {
      const next = t === "dark" ? "light" : "dark";
      localStorage.setItem(KEY, next);
      return next;
    });
  }, []);

  return <ThemeCtx.Provider value={{ theme, toggle }}>{children}</ThemeCtx.Provider>;
}

export const useTheme = () => useContext(ThemeCtx);
