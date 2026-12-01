/** UI presets are suggestions, never server authorization. The backend validates every save. */
export type ProviderPreset = {
    name: string;
    endpoint: string;
    setupUrl: string;
    tools: readonly string[];
    credentialHelp: string;
};

const googleSetup = "https://developers.google.com/workspace/guides/configure-mcp-servers";
const googleHelp =
    "Use a user-authorized OAuth access token for this MCP API. Client IDs, client secrets and refresh tokens are not bearer tokens. Automatic OAuth login and refresh are not included.";

export const providerPresets: Record<string, ProviderPreset> = {
    gmail: {
        name: "gmail",
        endpoint: "https://gmailmcp.googleapis.com/mcp/v1self",
        setupUrl: googleSetup,
        tools: ["search_threads", "get_thread", "get_message", "list_labels"],
        credentialHelp: googleHelp,
    },
    drive: {
        name: "google-drive",
        endpoint: "https://drivemcp.googleapis.com/mcp/v1self",
        setupUrl: googleSetup,
        tools: ["search_files", "get_file_metadata", "read_file_content", "list_recent_files"],
        credentialHelp: googleHelp,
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
    },
    calendar: {
        name: "google-calendar",
        endpoint: "https://calendarmcp.googleapis.com/mcp/v1self",
        setupUrl: googleSetup,
        tools: ["list_calendars", "list_events", "get_event", "search_events"],
        credentialHelp: googleHelp,
    },
    slack: {
        name: "slack",
        endpoint: "https://mcp.slack.com/mcp",
        setupUrl: "https://docs.slack.dev/ai/slack-mcp-server/",
        tools: [],
        credentialHelp:
            "Slack requires a compatible OAuth client and token. Review the provider documentation; native OAuth authorization is not included.",
    },
    microsoft: {
        name: "microsoft-365",
        endpoint: "",
        setupUrl: "https://entra.microsoft.com/",
        tools: [],
        credentialHelp:
            "Supply an administrator-reviewed, service-specific remote MCP endpoint and its compatible access token. No universal Microsoft 365 endpoint is assumed.",
    },
    notion: {
        name: "notion",
        endpoint: "https://mcp.notion.com/mcp",
        setupUrl: "https://www.notion.com/help/notion-mcp",
        tools: [],
        credentialHelp:
            "Notion requires a supported OAuth authorization and workspace permissions. An integration secret is not necessarily a valid MCP bearer token.",
    },
    custom: {
        name: "custom-mcp",
        endpoint: "",
        setupUrl: "",
        tools: [],
        credentialHelp:
            "Use only a reviewed HTTPS MCP endpoint and a token issued for that endpoint, or no authentication if the server explicitly supports it.",
    },
};
