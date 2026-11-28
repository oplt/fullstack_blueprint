import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import { resources, supportedLanguages, type SupportedLanguage } from "./resources";

const LANGUAGE_STORAGE_KEY = "fullstack-blueprint.language";

function languageStorage(): Storage | undefined {
    if (typeof window === "undefined") return undefined;
    try {
        return window.localStorage;
    } catch {
        return undefined;
    }
}

function browserLanguage(): SupportedLanguage {
    if (typeof navigator === "undefined") return "en";
    const candidate = navigator.languages?.[0] ?? navigator.language ?? "en";
    const base = candidate.toLowerCase().split("-")[0] as SupportedLanguage;
    return supportedLanguages.includes(base) ? base : "en";
}

export function readLanguage(storage: Storage | undefined = languageStorage()): SupportedLanguage {
    try {
        const stored = storage?.getItem(LANGUAGE_STORAGE_KEY)?.toLowerCase().split("-")[0] as
            SupportedLanguage | undefined;
        return stored && supportedLanguages.includes(stored) ? stored : browserLanguage();
    } catch {
        return browserLanguage();
    }
}

export function languageDirection(language: string): "ltr" | "rtl" {
    return ["ar", "fa", "he", "ur"].includes(language.toLowerCase().split("-")[0]) ? "rtl" : "ltr";
}

export const i18nInstance = i18n;
if (!i18n.isInitialized) {
    void i18n.use(initReactI18next).init({
        resources,
        lng: readLanguage(),
        fallbackLng: "en",
        supportedLngs: supportedLanguages,
        interpolation: { escapeValue: false },
        returnNull: false,
        pluralSeparator: "_",
    });
}

function readStoredLanguage(storage: Storage | undefined): string | null {
    try {
        return storage?.getItem(LANGUAGE_STORAGE_KEY) ?? null;
    } catch {
        return null;
    }
}

function writeStoredLanguage(storage: Storage | undefined, value: string | null): void {
    try {
        if (value === null) storage?.removeItem(LANGUAGE_STORAGE_KEY);
        else storage?.setItem(LANGUAGE_STORAGE_KEY, value);
    } catch {
        /* storage is optional */
    }
}

export async function setLanguage(
    language: SupportedLanguage,
    storage: Storage | undefined = languageStorage(),
): Promise<void> {
    // Persist the explicit choice before changing i18n. LanguageDocumentSync
    // reacts to the language change and must see the stored preference, or it
    // races to restore the deployment default and reverts the user's choice.
    const previous = readStoredLanguage(storage);
    writeStoredLanguage(storage, language);
    try {
        await i18n.changeLanguage(language);
    } catch (error) {
        writeStoredLanguage(storage, previous);
        throw error;
    }
}
