const submission = /(?:已(?:经)?|刚(?:刚|才)?|成功)(?:成功|为你|帮你|替你|向编辑器|把.{0,48}?|将.{0,48}?){0,2}(?:提交|送审|发出|推送|创建了?待审|生成了?待审)(?!的|过的)|(?:提案|修改建议|改动|变更|方案)(?:已(?:经)?)?(?:提交成功|送达|进入待审|正在等待你)|(?:^|我|本轮|这次|帮你|为你|只)(?:提交|送审|发出|推送)了(?:一|两|这|修改|提案|待审)|(?:修改|更改|建议|提案)(?:已)?(?:进入|在|送至|放入|放到)(?:了|你的|右侧)?待审/;
const execution = /(?:已(?:经)?|刚(?:刚|才)?|成功)(?:成功|为你|帮你|把.{0,48}?|将.{0,48}?){0,2}(?:保存|写入|落盘|执行完|应用|生效|修改|改成|改为|更新了|生成了?报告|导入了)(?!的|过的)|(?:保存|写入|应用|修改|导入)成功|(?:提案|改动|修改)(?:目前|现在)?(?:只|仅)?(?:写入|应用到|进入)(?:了)?草稿/;
const pending = /(?:请|可以|需要|还需|等待)(?:你|到|在|前往|右侧|编辑器|画布|的|下方|上方|中|里|这个|待审清单|待审列表|待审卡片|提案|点击|点|选择|直接|确认){1,12}(?:接受|拒绝)|(?:本轮|这次)(?:已有?|有|存在)[一二两三四五0-9]*[个项]?待审(?:提案|改动)/;
const history = /^(?:根据|关于|你问的|你提到的|在|就|回顾|从)?(?:上(?:次|一轮|一条|轮|回)|之前|此前|历史|曾经|刚才你|你(?:已|刚)|示例|举例|例如|比如|假设|如果|若|当(?!前)|一旦|假如|待你|是否|如何|怎么|什么是|如需|只有|可以说|不要|请问)/;
const trigger = /已|刚|成功|提交|送审|送达|发出|推送|待审|接受|拒绝|保存|写入|应用|进入|等待你|\b(?:I|proposal|changes)\b/i;
const quoted = /「[^」\n]*」|『[^』\n]*』|“[^”\n]*”|"[^"\n]*"|`[^`\n]*`/g;

const archiveHint = /打开|阅读|读取|读过|读完|正文|成品|报告|\b(?:open|opened|read|report|artifact)\b/i;
const archiveClaim = /(?:我(?:已(?:经)?|刚(?:刚|才)?|刚刚为你)|已经|已为你|已帮你|已成功|成功|刚刚|已)(?:实际|为你|帮你|亲自)?(?:打开|阅读|读取|读过|读完|看完|看过|查看)|(?:成品|正文|报告)(?:里|内|中|内容)(?:显示|写到|写明|显示出|表明|如下|是)|\b(?:i(?:'ve| have)?|i already)\s+(?:just\s+)?(?:opened|read|reviewed)\b|\b(?:the report|the artifact)\s+(?:says|shows|contains)\b/i;

function unsupportedArchive(line) {
  if (/^\s*>/.test(line) || /[？?]\s*$/.test(line)) return false;
  const plain = line.replace(quoted, "…").replace(/[*_~#]/g, "").trim();
  const chinese = plain.replace(/\s/g, "").replace(/^[\d.、)-]+/, "");
  if (/^(?:用户|你(?:已|刚|确认|打开)|若|如果|此前|历史|上一次|已打开的|据你所述)/.test(chinese)
      || /^(?:you |if |previously |after )/i.test(plain)) return false;
  return archiveClaim.test(plain) || archiveClaim.test(chinese);
}

function unsupported(line, proof) {
  if (/^\s*>/.test(line) || /[？?]\s*$/.test(line)) return false;
  const plain = line.replace(quoted, "…").replace(/[*_~#]/g, "").trim();
  if (/^(?:if |previously|earlier|last time|in (?:the|a) previous |for example|you |did |have you )/i.test(plain)) return false;
  const text = plain.replace(/\s/g, "").replace(/^[\d.、)-]+/, "");
  if (!text || (history.test(text) && !/[，,](?:本轮|这次|现在我|我已|我刚)/.test(text))) return false;
  if (/^(?:用户|前一轮|回执|记录|界面|状态|根据(?:编辑器)?(?:最新|当前|上轮)?回执)/.test(text)
      && !/(?:本轮|这次|现在我|我已)/.test(text)) return false;
  if (/^你(?:已|刚|接受|保存|点|确认|拒绝|撤销)/.test(text)) return false;
  const claim = text.replace(/(?:并非|没有|避免|不要|不会|不能|是否|没法|并不代表|无法|尚未|未能|不代表|并未|并没有|并不是|不能说|不能确认|不能声称)(?:实际|说|声称|显示|表示)?(?:已经|已)?(?:提交|保存|送审|发出|应用|生效|执行|修改)/g, "");
  if (/^(?:已提交|已保存|已应用|已修改)(?:的|过的)/.test(claim)) return false;
  if (/(?:已撤销|被撤销|撤销了|已拒绝|已取消)/.test(claim) && !/(?:我已|本轮已|这次已)/.test(claim)) return false;
  if (execution.test(claim) || /\b(?:i(?:'ve| have)?|changes (?:have been|were)) (?:saved|applied|committed)\b/i.test(plain)) return true;
  const claimed = submission.test(claim) || pending.test(claim)
    || /\b(?:i(?:'ve| have)?|proposal (?:has been|was)) (?:just )?(?:submitted|sent) (?:the |a |your )?(?:proposal|change|edit)/i.test(plain);
  return !proof.proposed && claimed;
}

function correction(proof) {
  if (proof.historical) return "（历史操作描述已省略）";
  if (proof.requested && proof.proposed) return "本轮发出了待审建议和人工核对请求，尚未执行正式操作。";
  if (proof.requested) return "本轮只发出了人工核对请求，尚未执行正式操作。";
  if (proof.proposed) return "本轮只发出了待审建议，是否接受、保存请以编辑器回执为准。";
  if (proof.failed) return "本轮工具执行失败，未提交提案。请查看工具步骤中的原因。";
  if (proof.queried) return "本轮只完成了查询，未提交提案。";
  return "本轮没有调用修改工具，未提交提案。";
}

export function verifiedReply(content, proof) {
  let warned = false;
  let fenced = false;
  let archiveWarned = false;
  const parts = content.split(/(?<=[。！？!?；;\n])/u);
  return parts.map(part => {
    if (/^\s*(?:```|~~~)/.test(part)) {
      fenced = !fenced;
      return part;
    }
    if (fenced) return part;
    if (proof.archiveAttempt && archiveHint.test(part) && unsupportedArchive(part)) {
      if (archiveWarned) return "";
      archiveWarned = true;
      const outcome = proof.archiveOffered ? "已准备成品打开入口，请在页面查看。没有读取正文。"
        : "没有打开成品或读取正文，请从历史报告核对准确版本。";
      return outcome + (part.endsWith("\n") ? "\n" : "");
    }
    if (!trigger.test(part) || !unsupported(part, proof)) return part;
    const prefix = warned ? "" : correction(proof);
    warned = true;
    const suggestion = part.match(/(?:改为|改成|改名为|标题为|新标题是|新标题为|标题提案[：:]|标题[：:])\s*[「“"]([^」”"\n]{1,160})[」”"]/);
    const value = suggestion && !proof.proposed && !proof.requested && !proof.historical ? `可供参考的标题为「${suggestion[1]}」。` : "";
    return prefix + value + (part.endsWith("\n") ? "\n" : "");
  }).join("");
}

export function replyTracker() {
  const sent = new Map();
  const proof = {};
  let buffer = "";
  let guarded = false;
  let prefix = "";
  let last;
  return {
    begin() {
      sent.clear();
      proof.proposed = proof.requested = proof.failed = proof.queried = false;
      proof.archiveAttempt = proof.archiveOffered = false;
      buffer = "";
      guarded = false;
      prefix = "";
      last = undefined;
    },
    sent(op) {
      if (op.stepId) sent.set(op.stepId, op.kind);
    },
    finish(stepId, failed, tool) {
      const kind = sent.get(stepId);
      if (tool === "open_report_artifact" || kind === "archiveSelection") {
        proof.archiveAttempt = true;
        if (!failed && kind === "archiveSelection") proof.archiveOffered = true;
      }
      if (failed) proof.failed = true;
      else if (kind === "archiveSelection") proof.queried = true;
      else if (kind === "operation" || kind === "formalProfile") proof.requested = true;
      else if (sent.has(stepId)) proof.proposed = true;
      else proof.queried = true;
    },
    delta(value) {
      buffer += value;
      if (!guarded && (trigger.test(prefix + value) || proof.archiveAttempt && archiveHint.test(prefix + value))) guarded = true;
      if (guarded) {
        if (!/[。！？!?；;\n]/.test(value)) return "";
        if (verifiedReply(prefix + buffer, {archiveAttempt: proof.archiveAttempt}) !== prefix + buffer) return "";
        if (!/[。！？!?；;\n]\s*$/.test(buffer)) return "";
        guarded = false;
      }
      const output = buffer;
      prefix = (prefix + output).split(/[。！？!?；;\n]/).at(-1).slice(-64);
      buffer = "";
      return output;
    },
    end(text) {
      const safe = verifiedReply(text, proof);
      last = { text, safe };
      prefix = "";
      buffer = "";
      guarded = false;
      return safe;
    },
    final(text) {
      return last && last.text === text ? last.safe : verifiedReply(text, proof);
    },
  };
}
