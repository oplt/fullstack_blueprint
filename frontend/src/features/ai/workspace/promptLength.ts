export const MAX_PROMPT_LENGTH = 32_000;

export function fitsPrompt(value: string): boolean {
    if (value.length <= MAX_PROMPT_LENGTH) return true;
    return value.length <= 2 * MAX_PROMPT_LENGTH && Array.from(value).length <= MAX_PROMPT_LENGTH;
}
