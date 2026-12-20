import { language, setLanguage } from ".";

export function LanguageSwitch() {
  return (
    <div className="language-switch" role="group" aria-label="Ngôn ngữ / Language" translate="no">
      <button type="button" aria-pressed={language === "vi"} onClick={() => setLanguage("vi")}>
        Tiếng Việt
      </button>
      <button type="button" aria-pressed={language === "en"} onClick={() => setLanguage("en")}>
        English
      </button>
    </div>
  );
}
