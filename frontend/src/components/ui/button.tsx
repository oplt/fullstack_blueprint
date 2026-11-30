/* eslint-disable react-refresh/only-export-components */
import { Button as ButtonPrimitive } from "@base-ui/react/button";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
    "group/button inline-flex shrink-0 items-center justify-center border border-transparent bg-clip-padding whitespace-nowrap transition-colors duration-(--motion-fast) ease-ui select-none active:not-aria-[haspopup]:translate-y-px disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:shrink-0 text-sm/5 font-medium rounded-sm control-focus [--button-icon-size:1rem] [&_svg:not([class*='size-'])]:size-(--button-icon-size) aria-invalid:border-destructive",
    {
        variants: {
            variant: {
                default: "bg-primary text-primary-foreground hover:bg-primary/80",
                outline:
                    "hover:bg-muted hover:text-foreground aria-expanded:bg-muted aria-expanded:text-foreground border-input bg-card",
                secondary:
                    "bg-secondary text-secondary-foreground hover:bg-[color-mix(in_oklch,var(--secondary),var(--foreground)_5%)] aria-expanded:bg-secondary aria-expanded:text-secondary-foreground",
                ghost: "hover:bg-muted hover:text-foreground aria-expanded:bg-muted aria-expanded:text-foreground",
                "nav-ghost": "border-input bg-card text-foreground hover:bg-muted hover:text-foreground",
                marketing:
                    "bg-primary text-primary-foreground hover:bg-primary/80 rounded-full text-base/5 font-medium",
                "marketing-secondary":
                    "rounded-full border-input bg-card text-foreground text-base/5 font-medium hover:bg-muted",
                category:
                    "min-h-11 rounded-[64px] border-input bg-card text-left text-sm/5 font-medium whitespace-normal hover:bg-muted aria-pressed:bg-primary aria-pressed:text-primary-foreground",
                destructive: "status-error hover:bg-destructive/20 dark:hover:bg-destructive/30",
                link: "content-link underline-offset-4",
            },
            size: {
                default: "h-(--control-height) gap-1.5 px-3.5",
                nav: "h-(--control-height) gap-1.5 px-1.5",
                category: "min-h-11 gap-1.5 px-4 text-sm/5 font-medium",
                xs: "h-(--control-height-compact) min-h-(--control-height-compact) gap-1 rounded-sm has-data-[icon=inline-end]:pr-1.5 has-data-[icon=inline-start]:pl-1.5 px-2 text-xs/4 font-medium [--button-icon-size:0.75rem]",
                sm: "h-(--control-height-compact) min-h-(--control-height-compact) gap-1 rounded-sm has-data-[icon=inline-end]:pr-1.5 has-data-[icon=inline-start]:pl-1.5 px-2.5 text-sm/5 font-medium [--button-icon-size:0.875rem]",
                lg: "h-(--control-height) gap-1.5 px-3.5",
                icon: "size-11 rounded-full p-0",
                "icon-xs": "size-8 rounded-full p-0 [--button-icon-size:0.75rem]",
                "icon-sm": "size-8 rounded-full p-0 [--button-icon-size:0.875rem]",
            },
        },
        compoundVariants: [
            { variant: "nav-ghost", size: "default", class: "px-1.5" },
            { variant: "category", size: "default", class: "px-4" },
        ],
        defaultVariants: {
            variant: "default",
            size: "default",
        },
    },
);

function Button({
    className,
    variant = "default",
    size = "default",
    ...props
}: ButtonPrimitive.Props & VariantProps<typeof buttonVariants>) {
    return (
        <ButtonPrimitive
            data-slot="button"
            data-variant={variant}
            data-size={size}
            className={cn(buttonVariants({ variant, size }), className)}
            {...props}
        />
    );
}

export { Button, buttonVariants };
