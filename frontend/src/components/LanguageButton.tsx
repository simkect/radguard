import { t, useLanguage } from "../lib/i18n";
import { GlobeIcon } from "./Icons";

export function LanguageButton() {
  const { lang, setLang } = useLanguage();
  const next = lang === "en" ? "me" : "en";
  const label = next === "me" ? t("Switch to Montenegrin") : t("Switch to English");
  return (
    <button
      type="button"
      className="icon-btn lang-btn"
      onClick={() => setLang(next)}
      aria-label={label}
      title={label}
    >
      <GlobeIcon size={17} />
      <span className="lang-code">{lang === "me" ? "ME" : "EN"}</span>
    </button>
  );
}
