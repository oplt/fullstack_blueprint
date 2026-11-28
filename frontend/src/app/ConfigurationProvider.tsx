import { type PropsWithChildren, useMemo } from "react";

import {
    ApplicationConfigurationContext,
    createApplicationConfiguration,
} from "./configuration";

import type {
    ApplicationConfigurationInput,
} from "./configuration";

export function ApplicationConfigurationProvider({
    children,
    configuration,
}: PropsWithChildren<{
    configuration?: ApplicationConfigurationInput;
}>) {
    const value = useMemo(
        () => createApplicationConfiguration(configuration),
        [configuration],
    );
    return (
        <ApplicationConfigurationContext.Provider value={value}>
            {children}
        </ApplicationConfigurationContext.Provider>
    );
}
