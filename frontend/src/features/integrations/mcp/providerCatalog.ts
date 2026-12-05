/** UI presets are suggestions, never server authorization. The backend validates every save. */
export type ProviderPreset = {
    name: string;
    endpoint: string;
    setupUrl: string;
    tools: readonly string[];
    credentialHelp: string;
    /** Status of this preset: 'preset_only' means no authenticated verification has been performed.
     *  'configured' means an endpoint is configured but not yet verified.
     *  'authenticated' means discovery/tools/list was successfully verified.
     *  'denied_access' means access was explicitly denied or blocked.
     */
    status: "preset_only" | "configured" | "authenticated" | "denied_access";
};

/** UI provider preset status record.
 *  Tracks the current verified status of each preset.
 *  Starts as 'preset_only' for all presets; can be updated upon successful
 *  authenticated discovery/tools/list verification with real credentials.
 */
export type ProviderPresetStatus = {
    name: string;
    status: "preset_only" | "configured" | "authenticated" | "denied_access";
};

/** Map of provider preset names to their current verified status.
 *  Starts as 'preset_only' for all presets; can be updated upon successful
 *  authenticated discovery/tools/list verification with real credentials.
 */
export const providerPresetStatus: Record<string, "preset_only" | "configured" | "authenticated" | "denied_access"> = {
    gmail: "preset_only",
    drive: "preset_only",
    github: "preset_only",
    calendar: "preset_only",
    slack: "preset_only",
    "microsoft-365": "preset_only",
    notion: "preset_only",
    custom: "preset_only",
};

/** UI presets are suggestions, never server authorization. The backend validates every save. */
export type ProviderPresetInfo = ProviderPreset & {
    status: "preset_only" | "configured" | "authenticated" | "denied_access";
};

/** Map of provider preset names to their full info including status.
 *  All start as 'preset_only' — actual 'authenticated' status requires
 *  successful discovery/tools/list verification with real provider credentials.
 */
export const providerPresetInfo: Record<string, ProviderPresetInfo> = {
    gmail: {
        name: "gmail",
        endpoint: "https://gmailmcp.googleapis.com/mcp/v1self",
        setupUrl: "https://developers.google.com/workspace/guides/configure-mcp-servers",
        tools: ["search_threads", "get_thread", "get_message", "list_labels"],
        credentialHelp:
            "Use a user-authorized OAuth access token for this MCP API. Client IDs, client secrets and refresh tokens are not bearer tokens. Automatic OAuth login and refresh are not included.",
        status: "preset_only",
    },
    drive: {
        name: "google-drive",
        endpoint: "https://drivemcp.googleapis.com/mcp/v1self",
        setupUrl: "https://developers.google.com/workspace/guides/configure-mcp-servers",
        tools: ["search_files", "get_file_metadata", "read_file_content", "list_recent_files"],
        credentialHelp:
            "Use a user-authorized OAuth access token for this MCP API. Client IDs, client secrets and refresh tokens are not bearer tokens. Automatic OAuth login and refresh are not included.",
        status: "preset_only",
    },
    github: {
        name: "github",
        endpoint: "https://api.githubcopilot.com/mcp/readonly",
        setupUrl: "https://github.com/settings/personal-access-tokens",
        tools: [
            "search_repositories",
            "get_file_contents",
            "list_issues",
            "search_issues",
            "issue_read",
            "list_pull_requests",
            "pull_request_read",
        ],
        credentialHelp:
            "Use a fine-grained personal access token limited to the required repositories and read-only permissions.",
        status: "preset_only",
    },
    calendar: {
        name: "google-calendar",
        endpoint: "https://calendarmcp.googleapis.com/mcp/v1self",
        setupUrl: "https://developers.google.com/workspace/guides/configure-mcp-servers",
        tools: ["list_calendars", "list_events", "get_event", "search_events"],
        credentialHelp:
            "Use a user-authorized OAuth access token for this MCP API. Client IDs, client secrets and refresh tokens are not bearer tokens. Automatic OAuth login and refresh are not included.",
        status: "preset_only",
    },
    slack: {
        name: "slack",
        endpoint: "https://mcp.slack.com/mcp",
        setupUrl: "https://docs.slack.dev/ai/slack-mcp-server/",
        tools: [],
        credentialHelp:
            "Slack requires a compatible OAuth client and token. Review the provider documentation; native OAuth authorization is not included.",
        status: "preset_only",
    },
    "microsoft-365": {
        name: "microsoft-365",
        endpoint: "",
        setupUrl: "https://entra.microsoft.com/",
        tools: [],
        credentialHelp:
            "Supply an administrator-reviewed, service-specific remote MCP endpoint and its compatible access token. No universal Microsoft 365 endpoint is assumed.",
        status: "preset_only",
    },
    notion: {
        name: "notion",
        endpoint: "https://mcp.notion.com/mcp",
        setupUrl: "https://www.notion.com/help/notion-mcp",
        tools: [],
        credentialHelp:
            "Notion requires a supported OAuth authorization and workspace permissions. An integration secret is not necessarily a valid MCP bearer token.",
        status: "preset_only",
    },
    custom: {
        name: "custom-mcp",
        endpoint: "",
        setupUrl: "",
        tools: [],
        credentialHelp:
            "Use only a reviewed HTTPS MCP endpoint and a token issued for that endpoint, or no authentication if the server explicitly supports it.",
        status: "preset_only",
    },
};

export const providerPresets: Record<
    string,
    ProviderPreset & { status: ProviderPresetInfo["status"] }
> = providerPresetInfo;
