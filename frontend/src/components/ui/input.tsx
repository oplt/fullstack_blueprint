import * as React from "react";
import { Input as InputPrimitive } from "@base-ui/react/input";
import { cn } from "@/lib/utils";

export const inputClassName =
    "form-control h-11 file:inline-flex file:h-6 file:border-0 file:bg-transparent file:text-sm/5 font-medium file:text-foreground";

function Input({ className, type, ...props }: React.ComponentProps<"input">) {
    return <InputPrimitive type={type} data-slot="input" className={cn(inputClassName, className)} {...props} />;
}

export { Input };
