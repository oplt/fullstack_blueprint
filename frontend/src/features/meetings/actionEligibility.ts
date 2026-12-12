import type { MeetingAction } from "./types";

// The execution endpoint accepts approvals for 24 hours; the server rechecks this.
export function approvalExpired(action: MeetingAction) {
    return Boolean(action.approved_at && Date.parse(action.approved_at) < Date.now() - 24 * 60 * 60 * 1000);
}

export function canExecuteAction(action: MeetingAction) {
    return action.status === "approved" && action.resolution_status === "resolved" && !approvalExpired(action);
}
