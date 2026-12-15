/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      fontFamily: {
        sans: ['"Segoe UI"', "Inter", "system-ui", "-apple-system", "Roboto", "Helvetica Neue", "Arial", "sans-serif"],
        mono: ['"Cascadia Mono"', "Consolas", "ui-monospace", "monospace"],
      },
      colors: {
        azure: {
          50: "#eff6fc",
          100: "#deecf9",
          200: "#c7e0f4",
          300: "#71afe5",
          400: "#2b88d8",
          500: "#0078d4",
          600: "#106ebe",
          700: "#005a9e",
          800: "#004578",
          900: "#003153",
        },
      },
      boxShadow: {
        card: "0 1.6px 3.6px rgba(0,0,0,.08), 0 0.3px 0.9px rgba(0,0,0,.06)",
      },
    },
  },
  plugins: [],
};
