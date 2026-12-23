// The system Zazen runs on (not the one the browser runs on: a Linux server is used from another computer).
import { toast } from "sonner"
import { api } from "@/lib/api"

let server = "win32"
export const setPlatform = (p?: string) => { if (p) server = p }
/** A server without a desktop: no Explorer, no tray, no window. */
export const isServer = () => server !== "win32"

export const revealLabel = () => (isServer() ? "Copy path" : "Show in Explorer")
/** Show the file in Explorer; a server has no file manager to open, so its path is copied instead. */
export function reveal(path: string) {
  if (!isServer()) return api.open(path, "reveal")
  return navigator.clipboard.writeText(path).then(() => { toast.success("Path copied") }, () => { toast.error(path) })
}
