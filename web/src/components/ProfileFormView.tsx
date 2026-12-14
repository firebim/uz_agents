import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import {
  INDUSTRIES,
  registeredMonthOptions,
  registeredYearOptions,
  validateProfileForm,
  type FieldErrors,
  type ProfileForm,
} from "../app/flows";
import { LANGUAGE_NAMES, UI_LANGUAGES } from "../i18n";
import type { Lang, ProfileInput } from "../types/contracts";

export interface ProfileFormViewProps {
  initial: ProfileForm;
  today: string;
  /** Profile screen only: the `selected` switch (REQ-040-13). */
  showSelected: boolean;
  onLanguage(lang: Lang): void;
  onSubmit(input: ProfileInput): Promise<FieldErrors | null>;
}

function Field({ id, label, error, children }: { id: string; label: string; error?: string; children: ReactNode }) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-sm text-tg-hint">
        {label}
      </label>
      {children}
      {error && (
        <p data-testid={`error-${id}`} className="text-sm text-tg-destructive">
          {t(error)}
        </p>
      )}
    </div>
  );
}

const input = "rounded border border-tg-hint bg-tg-bg px-2 py-1 text-tg-text";

/**
 * Onboarding and profile form (REQ-040-9~11). Asks nothing that identifies a person:
 * no name, passport, phone or job-seeker number (constitution 3).
 */
export function ProfileFormView({ initial, today, showSelected, onLanguage, onSubmit }: ProfileFormViewProps) {
  const { t } = useTranslation();
  const [form, setForm] = useState<ProfileForm>(initial);
  const [errors, setErrors] = useState<FieldErrors>({});
  const [busy, setBusy] = useState(false);
  const set = <K extends keyof ProfileForm>(key: K, value: ProfileForm[K]) => setForm((f) => ({ ...f, [key]: value }));

  const years = registeredYearOptions(today);
  const months = form.year === "" ? [] : registeredMonthOptions(today, Number(form.year));

  const submit = async (e: { preventDefault(): void }) => {
    e.preventDefault();
    const checked = validateProfileForm(form, today);
    if (!checked.ok) {
      setErrors(checked.errors);
      return;
    }
    setErrors({});
    setBusy(true);
    try {
      const result = await onSubmit(checked.input);
      if (result) setErrors(result); // inputs are kept (REQ-040-11)
    } finally {
      setBusy(false);
    }
  };

  return (
    <form data-testid="profile-form" onSubmit={submit} noValidate className="flex flex-col gap-3">
      {errors.form && (
        <p data-testid="error-form" role="alert" className="text-sm text-tg-destructive">
          {t(errors.form)}
        </p>
      )}
      <Field id="lang" label={t("profile.lang")}>
        <select
          id="lang"
          className={input}
          value={form.lang}
          onChange={(e) => {
            const lang = e.target.value as Lang;
            set("lang", lang);
            onLanguage(lang);
          }}
        >
          {UI_LANGUAGES.map((l) => (
            <option key={l} value={l}>
              {LANGUAGE_NAMES[l]}
            </option>
          ))}
        </select>
      </Field>
      <Field id="registered_ym" label={t("profile.registered_ym")} error={errors.registered_ym}>
        <div className="flex gap-2">
          <select
            id="registered_ym"
            data-testid="registered-year"
            className={input}
            value={form.year}
            onChange={(e) => {
              const year = e.target.value;
              const allowed = year === "" ? [] : registeredMonthOptions(today, Number(year));
              setForm((f) => ({ ...f, year, month: allowed.includes(Number(f.month)) ? f.month : "" }));
            }}
          >
            <option value="">-</option>
            {years.map((y) => (
              <option key={y} value={String(y)}>
                {y}
              </option>
            ))}
          </select>
          <select
            data-testid="registered-month"
            aria-label={t("profile.registered_ym")}
            className={input}
            value={form.month}
            onChange={(e) => set("month", e.target.value)}
          >
            <option value="">-</option>
            {months.map((m) => (
              <option key={m} value={String(m)}>
                {String(m).padStart(2, "0")}
              </option>
            ))}
          </select>
        </div>
      </Field>
      <Field id="expiry_date_exact" label={t("profile.expiry_exact")} error={errors.expiry_date_exact}>
        <input
          id="expiry_date_exact"
          type="date"
          className={input}
          value={form.expiryExact}
          onChange={(e) => set("expiryExact", e.target.value)}
        />
      </Field>
      <Field id="industry" label={t("profile.industry")} error={errors.industry}>
        <select
          id="industry"
          className={input}
          value={form.industry}
          onChange={(e) => set("industry", e.target.value as ProfileForm["industry"])}
        >
          <option value="">-</option>
          {INDUSTRIES.map((code) => (
            <option key={code} value={code}>
              {t(`industry.${code}`)}
            </option>
          ))}
        </select>
      </Field>
      <Field id="eps_topik_score" label={t("profile.score")} error={errors.eps_topik_score}>
        <input
          id="eps_topik_score"
          inputMode="numeric"
          className={input}
          value={form.score}
          onChange={(e) => set("score", e.target.value)}
        />
      </Field>
      <Field id="birth_year" label={t("profile.birth_year")} error={errors.birth_year}>
        <input
          id="birth_year"
          inputMode="numeric"
          className={input}
          value={form.birthYear}
          onChange={(e) => set("birthYear", e.target.value)}
        />
      </Field>
      {showSelected && (
        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            data-testid="selected"
            checked={form.selected}
            onChange={(e) => set("selected", e.target.checked)}
          />
          <span>{t("profile.selected")}</span>
        </label>
      )}
      <button
        type="submit"
        data-testid="save"
        disabled={busy}
        className="rounded-lg bg-tg-button px-4 py-2 text-tg-button-text disabled:opacity-50"
      >
        {t("common.save")}
      </button>
    </form>
  );
}
