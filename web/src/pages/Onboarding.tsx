import { useApp } from "../app/context";
import { formFromProfile } from "../app/flows";
import { ProfileFormView } from "../components/ProfileFormView";

/** First run (REQ-040-9·12). The chosen language is sent as `lang` on save (REQ-040-8). */
export function Onboarding() {
  const app = useApp();
  return (
    <main data-testid="onboarding" className="p-4">
      <ProfileFormView
        initial={formFromProfile(null, app.lang)}
        today={app.config.today}
        showSelected={false}
        onLanguage={(lang) => void app.changeLanguage(lang)}
        onSubmit={(input) => app.saveProfile(input, "onboarding")}
      />
    </main>
  );
}
