import { createContext } from "react";
import type { DisplayPolicy } from "./numberDisplay";

export const NumberDisplayContext = createContext<DisplayPolicy | undefined>(undefined);
