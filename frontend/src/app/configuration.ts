import { createContext, useContext } from "react";

export type LayoutVariant =
    | "saas-dashboard"
    | "full-width-workspace"
    | "split-panel-workspace"
    | "authentication"
    | "settings"
    | "public-marketing"
    | "ai-conversation";

type BrandingConfiguration = {
    logo?: string;
    logoAlt?: string;
    favicon?: string;
};

export type ApplicationConfiguration = {
    appName: string;
    branding: BrandingConfiguration;
    defaultLanguage: "en" | "nl" | "fr";
    layoutVariants: Partial<Record<string, LayoutVariant>>;
};

export type ApplicationConfigurationInput = Partial<ApplicationConfiguration>;

export function createApplicationConfiguration(input: ApplicationConfigurationInput = {}): ApplicationConfiguration {
    return {
        appName: input.appName ?? "Fullstack Blueprint",
        branding: input.branding ?? {},
        defaultLanguage: input.defaultLanguage ?? "en",
        layoutVariants: input.layoutVariants ?? {},
    };
}

export const ApplicationConfigurationContext = createContext<ApplicationConfiguration>(
    createApplicationConfiguration(),
);

export function useApplicationConfiguration(): ApplicationConfiguration {
    return useContext(ApplicationConfigurationContext);
}
