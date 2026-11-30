import { Switch as SwitchPrimitive } from "@base-ui/react/switch";
import { cn } from "@/lib/utils";
function Switch({ className, size = "default", ...props }: SwitchPrimitive.Root.Props & { size?: "sm" | "default" }) {
    return (
        <SwitchPrimitive.Root
            data-slot="switch"
            data-size={size}
            className={cn(
                "peer group/switch relative inline-flex h-5 w-9 data-[size=sm]:h-4 data-[size=sm]:w-7 shrink-0 items-center rounded-full border border-transparent transition-colors duration-(--motion-fast) ease-ui control-focus disabled:cursor-not-allowed disabled:opacity-50 data-checked:bg-primary data-unchecked:bg-input",
                className,
            )}
            {...props}
        >
            <SwitchPrimitive.Thumb
                data-slot="switch-thumb"
                className="pointer-events-none block size-4 rounded-full bg-background ring-0 transition-transform duration-(--motion-fast) ease-ui group-data-[size=default]/switch:data-checked:translate-x-4 group-data-[size=sm]/switch:data-checked:translate-x-3 group-data-[size=sm]/switch:size-3"
            />
        </SwitchPrimitive.Root>
    );
}
export { Switch };
