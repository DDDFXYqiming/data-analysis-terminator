import { randomUUID } from "node:crypto";
import { tmpdir } from "node:os";
import { join } from "node:path";

export const agentDir = join(tmpdir(), "dat-chat-" + randomUUID());
for (const name of Object.keys(process.env)) {
  if (name.startsWith("PI_") && !name.startsWith("PI_SIDECAR_")) delete process.env[name];
}
process.env.PI_CODING_AGENT_DIR = agentDir;
process.env.PI_OFFLINE = "1";
process.env.PI_SKIP_VERSION_CHECK = "1";
