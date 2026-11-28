import { actionSchema, type GenerativeAction } from "./schemas";

export type ActionContext = { conversationId?: string; componentId?: string };
export type ActionResult = { status: "executed"; value?: unknown } | { status: "denied" | "failed"; reason: string };
export type ActionDispatcher = (action: GenerativeAction, context?: ActionContext) => Promise<ActionResult>;

async function guardedStep(
    check: () => boolean | Promise<boolean>,
    deniedReason: string,
): Promise<ActionResult | null> {
    try {
        if (await check()) return null;
        return { status: "denied", reason: deniedReason };
    } catch (error) {
        return { status: "failed", reason: error instanceof Error ? error.message : "Operation failed." };
    }
}

export function createGenerativeActionDispatcher(options: {
    authorize: (action: GenerativeAction, context: ActionContext) => boolean | Promise<boolean>;
    confirm?: (action: GenerativeAction, context: ActionContext) => boolean | Promise<boolean>;
    execute: (action: GenerativeAction, context: ActionContext) => unknown | Promise<unknown>;
}): ActionDispatcher {
    return async (rawAction, context = {}) => {
        const parsed = actionSchema.safeParse(rawAction);
        if (!parsed.success) return { status: "denied", reason: "Invalid action payload." };
        const action = parsed.data;

        const authorization = await guardedStep(() => options.authorize(action, context), "Action is not authorized.");
        if (authorization) return authorization;

        if (action.requiresConfirmation) {
            const confirmation = await guardedStep(
                () => options.confirm?.(action, context) ?? false,
                "Action was not confirmed.",
            );
            if (confirmation) return confirmation;
        }

        try {
            return { status: "executed", value: await options.execute(action, context) };
        } catch (error) {
            return { status: "failed", reason: error instanceof Error ? error.message : "Action execution failed." };
        }
    };
}
