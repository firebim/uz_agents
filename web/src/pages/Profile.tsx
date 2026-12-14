import { useApp } from "../app/context";
import { formFromProfile } from "../app/flows";
import { ProfileFormView } from "../components/ProfileFormView";

/** My info (REQ-040-8·13): language changes save at once, the form saves on `common.save`. */
export function Profile() {
  const app = useApp();
  return (
    <main data-testid="profile" className="p-4">
      <ProfileFormView
        initial={formFromProfile(app.me.profile, app.lang)}
        today={app.config.today}
        showSelected
        onLanguage={(lang) => void app.changeLanguage(lang)}
        onSubmit={(input) => app.saveProfile(input, "profile")}
      />
    </main>
  );
}
