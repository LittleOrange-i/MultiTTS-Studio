import { clsx } from "clsx";
import { twMerge } from "tailwind-merge";
/** shadcn 惯例的 cn 工具（clsx + tailwind-merge） */
export function cn(...inputs) {
    return twMerge(clsx(inputs));
}
