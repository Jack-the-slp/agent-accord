"use strict";

const byId = (id) => document.getElementById(id);
const phase = { discuss: ["讨论", 1], revise: ["起草方案", 2], agree: ["达成共识", 2], execute: ["执行", 3], review: ["审查", 4] };
const stageLabels = ["讨论", "达成共识", "执行", "审查"];
const status = {
  running: "运行中", agreed: "已达成共识", awaiting_approval: "等待你拍板", queued: "已批准，等待执行",
  no_agreement: "未达成共识", approval_expired: "审批已超时", execution_blocked: "执行受阻",
  review_passed: "审查通过", review_failed: "审查未通过", interrupted: "已中断", error: "运行出错",
  stopping: "停止中", stopped: "已停止",
};
const providerNames = {
  "qoder-cn": "Qoder CN", workbuddy: "WorkBuddy AI", claude: "Claude Code",
  doubao: "豆包", hermes: "Hermes Agent", opencode: "OpenCode", codex: "Codex CLI",
};
const loginGuidance = {
  opencode: ["如果模型服务商提示登录失败，在终端运行 ", "opencode auth login", "，为所选模型重新授权。"],
  workbuddy: ["在 WorkBuddy 中检查当前账号和模型是否可用。桌面端已打开时，CLI 调用仍可能遇到鉴权失败。"],
};
const timeFormat = new Intl.DateTimeFormat("zh-CN", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const dateFormat = new Intl.DateTimeFormat("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
const app = {
  active: null, next: null, token: "", data: null, index: "", detail: "",
  busy: false, sending: false, launching: false, feedback: "", models: new Map(), reuse: false, scan: 0,
  launchSelection: new Set(),
  planRun: null, approvalExpires: null, stopRun: null, stopError: null,
  projects: [],
};

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function showLoginGuidance(node, provider) {
  node.replaceChildren();
  const [before, command, after] = Object.hasOwn(loginGuidance, provider) ? loginGuidance[provider] : [];
  if (before) node.append(before);
  if (command) node.append(element("code", command), after);
}

async function api(path, options) {
  const response = await fetch(path, { cache: "no-store", ...options });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "看板请求失败");
  return data;
}

function setOptions(select, items) {
  const selection = select.value;
  select.replaceChildren(...items.map(([key, label]) => new Option(label, key)));
  if (items.some(([key]) => key === selection)) select.value = selection;
}

function renderHistory(runs) {
  byId("runs").replaceChildren(...runs.map((run) => {
    const button = element("button", undefined, "run-button");
    button.type = "button";
    button.setAttribute("aria-current", String(run.id === app.active));
    button.append(element("span", run.title), element("small", status[run.status] || run.status));
    button.addEventListener("click", () => {
      if (app.active === run.id) return;
      app.next = null;
      byId("start-feedback").hidden = true;
      app.active = run.id;
      app.data = null;
      app.detail = "";
      app.feedback = "";
      byId("executor").replaceChildren();
      byId("phase-filter").value = "";
      byId("agent-filter").value = "";
      byId("run").hidden = true;
      byId("empty").hidden = false;
      renderHistory(runs);
      refresh();
    });
    return button;
  }));
  if (!runs.length) byId("runs").append(element("p", "暂无运行记录", "side-empty"));
}

function renderSteps(events, currentStatus) {
  const request = events.findLast((event) => event.kind === "request");
  const current = phase[request?.phase]?.[1] || 1;
  const agreed = current === 2 && events.some((event) => event.kind === "approval_required" ||
    (event.kind === "finished" && event.agreement));
  const done = agreed ? 2 : currentStatus === "review_passed" ? 4 : current - 1;
  const rows = stageLabels.map((label, index) => {
    const number = index + 1;
    const step = element("li", undefined, "step");
    const state = number <= done ? "done" : request && number === current ? "current" : "pending";
    step.dataset.state = state;
    if (state === "current") step.setAttribute("aria-current", "step");
    const labels = { done: "已完成", pending: "未开始", current: "进行中" };
    if (state === "current" && currentStatus === "interrupted") labels.current = "已中断";
    else if (state === "current" && events.at(-1)?.kind === "finished") {
      if (currentStatus === "stopped") labels.current = "已停止";
      else labels.current = ["error", "execution_blocked", "review_failed"].includes(currentStatus) ? "未通过" : "已结束";
    }
    const caption = element("span");
    caption.append(element("span", label), element("small", labels[state]));
    step.append(element("span", String(number), "step-index"), caption);
    return step;
  });
  byId("steps").replaceChildren(...rows);
}

function chatText(event) {
  const reply = event.reply;
  if (event.phase === "agree") return [reply.approve === true ? "同意" : "提出异议", reply.reason, "投票理由"];
  if (event.phase === "review") return [reply.pass === true ? "通过" : "需要修正", reply.findings, "审查发现"];
  if (event.phase === "execute") return [reply.completed === true ? "已执行" : "执行受阻", reply.summary, "执行结果"];
  if (event.phase === "revise") return ["", reply.plan, "候选方案"];
  return ["", reply.proposal, "建议方案"];
}

function inlineText(node, text) {
  for (const part of text.split(/(\*\*[^*\n]+\*\*|\x60[^\x60\n]+\x60)/)) {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      node.append(element("strong", part.slice(2, -2)));
    } else if (part.startsWith("\x60") && part.endsWith("\x60") && part.length > 2) {
      node.append(element("code", part.slice(1, -1)));
    } else if (part) {
      node.append(document.createTextNode(part));
    }
  }
}

function prose(text, container = element("div", undefined, "prose")) {
  container.replaceChildren();
  if (typeof text !== "string") return container;
  let list, fence;
  for (const line of text.split(/\r?\n/)) {
    const marker = line.match(/^\s*(\x60{3,}|~{3,})/);
    if (fence) {
      if (marker?.[1][0] === fence.marker[0] && marker[1].length >= fence.marker.length) {
        fence = null;
      } else {
        fence.code.append(document.createTextNode(line + "\n"));
      }
      continue;
    }
    if (marker) {
      const pre = element("pre");
      const code = element("code");
      pre.append(code);
      container.append(pre);
      fence = { code, marker: marker[1] };
      list = null;
      continue;
    }
    const numbered = [...line.matchAll(/(?:^|\s)(?:\((\d{1,2})\)|(\d{1,2})[.)、])\s+(?=\S)/g)];
    const parts = numbered.length > 1 && (numbered[0][1] || numbered[0][2]) === "1"
      ? [line.slice(0, numbered[0].index), ...numbered.map((value, i) => line.slice(value.index, numbered[i + 1]?.index))]
      : [line];
    for (const part of parts) {
      const value = part.trim();
      const item = value.match(/^(?:([-*+•])|\((\d{1,2})\)|(\d{1,2})[.)、])\s+(.+)$/);
      if (item) {
        const number = item[2] || item[3];
        const type = number ? "ol" : "ul";
        if (list?.localName !== type) {
          list = element(type);
          if (number) list.start = Number(number);
          container.append(list);
        }
        const li = element("li");
        inlineText(li, item[4]);
        list.append(li);
        continue;
      }
      list = null;
      if (!value) continue;
      const heading = value.match(/^#{1,6}\s+(.+)$/);
      if (heading) {
        const title = element("h5");
        inlineText(title, heading[1]);
        container.append(title);
        continue;
      }
      const sentences = value.length > 300
        ? value.split(/(?<=[。！？])(?=\S)|(?<=[.!?])(?=\s+[A-Z])/u)
        : [value];
      let paragraph = "";
      for (const [index, sentence] of sentences.entries()) {
        paragraph += sentence;
        if (paragraph.length < 160 && index < sentences.length - 1) continue;
        const block = element("p");
        inlineText(block, paragraph.trim());
        container.append(block);
        paragraph = "";
      }
    }
  }
  return container;
}

function capturedReply(turn) {
  const field = { discuss: "proposal", revise: "plan", agree: "reason", execute: "summary", review: "findings" }[turn.request.phase];
  for (const text of [turn.text, turn.lastChunk]) {
    try {
      const reply = JSON.parse(text.trim().replace(/^\x60{3}(?:json)?\s*([\s\S]*?)\s*\x60{3}$/i, "$1"));
      if (typeof reply?.[field] === "string" && reply[field].trim()) return reply;
    } catch {
      // The provider may still be emitting JSON.
    }
  }
  return null;
}

function conversation(events) {
  const turns = [];
  const latest = new Map();
  for (const event of events) {
    if (event.kind === "request") {
      const turn = { request: event, text: "", lastChunk: "", outcome: null, index: turns.length };
      turns.push(turn);
      latest.set(event.agent, turn);
    } else if (event.kind === "vote_recorded") {
      const turn = latest.get(event.agent);
      if (turn?.request.phase === "agree" && turn.request.plan_id === event.plan_id) turn.voteAccepted = true;
    } else if (["delta", "reply", "agent_error"].includes(event.kind)) {
      const turn = latest.get(event.agent);
      if (!turn || turn.request.phase !== event.phase || turn.outcome) continue;
      if (event.kind === "delta") {
        turn.lastChunk = event.text;
        turn.text += event.text;
      } else {
        turn.outcome = event;
      }
    }
  }
  const end = events.at(-1);
  const last = turns.at(-1);
  if (last && !last.outcome && end?.kind === "finished") last.outcome = end;
  return { turns, latest };
}

function agentActivity(turn, runStatus) {
  if (!turn) return ["idle", "未启动"];
  const { request, text, outcome } = turn;
  const label = phase[request.phase]?.[0] || "处理";
  if (outcome?.kind === "agent_error" || outcome?.status === "error") return ["error", "失败"];
  if (outcome?.status === "stopped") return ["idle", "已停止"];
  if (outcome?.kind === "finished") return ["idle", "已中断"];
  if (!outcome && runStatus === "interrupted") return ["idle", "已中断"];
  if (!outcome) return ["running", text ? "正在回复" : "正在" + label];
  if (runStatus === "awaiting_approval") return ["waiting", "等待拍板"];
  if (runStatus === "queued") return ["waiting", "已拍板"];
  if (["review_passed", "agreed"].includes(runStatus)) return ["done", "已完成"];
  return ["done", "已回复"];
}

function stageActivity(turn, runStatus, tracksVotes) {
  if (turn.outcome?.kind !== "reply") return agentActivity(turn, runStatus);
  const { request, outcome } = turn;
  if (request.phase === "agree" && tracksVotes && !turn.voteAccepted) return ["waiting", "未计票"];
  const [result] = chatText(outcome);
  if (["提出异议", "需要修正"].includes(result)) return ["waiting", result];
  if (result === "执行受阻") return ["error", result];
  return ["done", result || (request.phase === "revise" ? "已起草" : "已回复")];
}

function agentStages(agent, run, turnsByStage, { mode, executor, tracksVotes }) {
  const group = element("div", undefined, "agent-stages");
  group.setAttribute("role", "group");
  group.setAttribute("aria-label", agent.name + " 的阶段状态");
  for (const [index, stage] of stageLabels.entries()) {
    const turn = turnsByStage[index].get(agent.name);
    const excluded = (index >= 2 && mode === "plan") || (index === 2 && executor && executor !== agent.name) ||
      (index === 3 && (agent.review === false || executor === agent.name));
    const [state, activity] = turn ? stageActivity(turn, run.status, tracksVotes) : ["idle", excluded ? "未安排" : "未开始"];
    const cell = element(turn ? "button" : "div", undefined, "agent-stage");
    cell.dataset.state = state;
    cell.append(element("span", stage), element("strong", activity));
    if (turn) {
      cell.type = "button";
      cell.setAttribute("aria-label", `${agent.name} · ${stage} · ${activity}，查看消息`);
      cell.addEventListener("click", () => {
        byId("agent-filter").value = agent.name;
        byId("phase-filter").value = String(index + 1);
        renderMessages();
        const message = byId("turn-" + turn.index);
        message?.focus({ preventScroll: true });
        message?.scrollIntoView({ block: "start" });
      });
    }
    group.append(cell);
  }
  return group;
}

function runSummary(run, turns, finished) {
  const last = turns.at(-1);
  if (run.status === "error") {
    if (!last) return "协作未能启动。";
    const agent = last.request.agent;
    const error = last.outcome?.error || finished?.error || "";
    if (error.includes("火山方舟鉴权失败")) return "豆包的账号验证失败。请检查本机的火山方舟 API 配置。";
    if (error.includes("登录或鉴权失败")) return agent + " 的 CLI 登录失败。可完成登录后重试，或换一个 Agent。";
    if (/模型不可用|账户的模型权限/.test(error)) return agent + " 无法使用当前模型。请在重试前检查模型 ID 和账户权限。";
    if (error.includes("额度或计费")) return agent + " 的账户额度或计费异常。请检查模型服务商的账户。";
    if (error.includes("限流")) return agent + " 的请求被限流。可以稍后重试。";
    if (error.includes("网络连接失败")) return agent + " 无法连接模型服务。请确认网络可用后重试。";
    if (error.includes("timed out")) return agent + " 回复超时。可缩小任务范围后重试，或更换 Agent。";
    if (capturedReply(last)) return agent + " 已返回内容。这次运行中途出错，已收到的回复仍可查看。";
    return "停在" + (phase[last.request.phase]?.[0] || "处理") + "阶段，" + agent + " 的回复未能通过。";
  }
  if (run.status === "running" && last) return last.request.agent + " · " + agentActivity(last, run.status)[1];
  return {
    awaiting_approval: "参与者已同意同一版方案。请查看方案并选择执行 Agent。",
    queued: "执行者已指定，等待开始执行。",
    agreed: "参与者已同意同一版方案。可以查看每位 Agent 的投票理由。",
    no_agreement: "讨论结束时仍有异议。可在「达成共识」阶段查看不同意见。",
    approval_expired: "方案已达成共识，拍板时间已过。",
    execution_blocked: "执行受阻。可查看执行者报告的原因。",
    review_failed: "审查发现仍有待修正的问题。可查看审查意见。",
    review_passed: "执行完成，独立审查已通过。",
    interrupted: "协作已中断，仍可查看已收到的回复。",
    stopping: "已收到停止请求。若有调用正在进行，会等它返回或超时，再结束运行。",
    stopped: "协作已停止。仍可查看已收到的回复和已经产生的结果。",
  }[run.status] || "等待首位 Agent 开始。";
}

function renderMessages() {
  if (!app.data) return;
  const container = byId("messages");
  const expanded = new Map([...container.querySelectorAll("details[data-key]")].map((node) => [node.dataset.key, node.open]));
  const selectedPhase = byId("phase-filter").value;
  const selectedAgent = byId("agent-filter").value;
  const matches = (event) => (!selectedAgent || selectedAgent === event.agent)
    && (!selectedPhase || selectedPhase === String(phase[event.phase]?.[1]));
  const tracksVotes = app.data.events.some((event) => event.kind === "plan_round");
  const { turns } = conversation(app.data.events);
  const items = turns.filter(({ request }) => matches(request)).map((turn) => {
    const { request, text, outcome } = turn;
    const event = outcome?.agent ? outcome : request;
    const final = outcome?.kind === "reply";
    const [state, activity] = agentActivity(turn, app.data.run.status);
    const reply = final ? outcome.reply : capturedReply(turn);
    const [result, body, label] = reply ? chatText({ phase: request.phase, reply }) : [];
    const unconfirmed = final && request.phase === "agree" && tracksVotes && !turn.voteAccepted;
    const verdict = unconfirmed ? "未计票" : final ? result || "已回复" : activity;
    const article = element("article", undefined, "message");
    article.id = "turn-" + turn.index;
    article.tabIndex = -1;
    const message = element("div");
    const header = element("div", undefined, "meta");
    const date = element("time", timeFormat.format(new Date(event.at)));
    date.dateTime = event.at;
    header.append(element("strong", event.agent), element("span", phase[event.phase]?.[0], "badge"));
    if (verdict) {
      const negative = ["提出异议", "需要修正", "执行受阻", "未计票"].includes(verdict);
      const badge = element("span", verdict, negative ? "badge negative" : "badge");
      if (!final) badge.dataset.state = state;
      header.append(badge);
    }
    header.append(date);
    message.append(header);
    if (reply) {
      const display = element("div", undefined, "reply-body");
      const overview = typeof reply.overview === "string" ? reply.overview.trim() : "";
      if (overview) {
        const highlight = element("div", undefined, "reply-highlight");
        highlight.append(element("h4", "先看结论"), prose(overview));
        message.append(highlight);
      }
      if (typeof body === "string" && body.trim()) {
        const title = !final && outcome ? "已收到的" + label : label;
        display.append(element("h4", title, "reply-context"), prose(body));
      }
      if (typeof reply.explanation === "string" && reply.explanation.trim()) {
        display.append(element("h4", "依据与取舍", "reply-context"), prose(reply.explanation));
      }
      if (overview && display.childElementCount && (body?.length || 0) + (reply.explanation?.length || 0) > 320) {
        const details = element("details", undefined, "reply-details");
        details.dataset.key = app.active + ":" + turn.index + ":detail";
        details.open = expanded.get(details.dataset.key) ?? false;
        details.append(element("summary", "查看完整回复"), display);
        message.append(details);
      } else {
        message.append(display);
      }
    } else if (text) {
      const details = element("details", undefined, "reply-details");
      details.dataset.key = app.active + ":" + turn.index + ":output";
      details.open = expanded.get(details.dataset.key) ?? (state === "running");
      details.append(element("summary", state === "running" ? "正在接收 Agent 回复" : "查看已收到的输出"),
        element("p", text, "text-block raw-reply"));
      message.append(details);
    }
    if (!final && outcome?.error) message.append(element("p", outcome.error, "text-block error-text"));
    if (state === "running" && !text) message.append(element("p", "已发起调用，等待 Agent 输出。", "muted"));
    article.append(element("span", event.agent.slice(0, 1).toUpperCase(), "avatar"), message);
    return article;
  });
  if (!items.length) items.push(element("p", "暂无符合筛选条件的讨论记录。", "muted"));
  container.replaceChildren(...items);
}

function updateApprovalClock() {
  if (!app.approvalExpires || byId("approve-form").hidden) return;
  const seconds = Math.max(0, Math.ceil(app.approvalExpires - Date.now() / 1000));
  const minutes = Math.floor(seconds / 60);
  byId("approval-clock").textContent = seconds ? "审批剩余 " + minutes + " 分 " + seconds % 60 + " 秒" : "审批时间已到";
  if (!seconds) byId("approve-button").disabled = true;
}

function renderPlan(data) {
  const { run, events } = data;
  const first = events[0];
  const finished = events.findLast((event) => event.kind === "finished");
  const pending = events.findLast((event) => event.kind === "approval_required");
  const approved = events.findLast((event) => event.kind === "approved");
  const execution = events.findLast((event) => event.kind === "request" && event.phase === "execute");
  const executor = approved?.executor || finished?.executor || execution?.agent;
  const finalPlan = finished?.agreement || pending || execution;
  const rounds = events.filter((event) => event.kind === "plan_round");
  const picker = byId("round-select");
  if (app.planRun !== run.id) {
    picker.value = "";
    app.planRun = run.id;
  }
  byId("round-picker").hidden = rounds.length < 2;
  setOptions(picker, [["", "最新轮次"], ...rounds.slice(0, -1).map(({ round }) => [String(round), "第 " + round + " 轮"])]);
  const selected = picker.value ? rounds.find((round) => String(round.round) === picker.value) : rounds.at(-1);
  const plan = selected || finalPlan;
  const agreed = Boolean(plan && finalPlan?.plan_id === plan.plan_id && !picker.value);
  const votes = new Map(selected ? events.filter((event) => event.kind === "vote_recorded" &&
    event.round === selected.round && event.plan_id === selected.plan_id).map((event) => [event.agent, event]) : []);
  const voteList = byId("vote-list");
  const voteSummary = byId("vote-summary");
  voteSummary.hidden = voteList.hidden = !selected;
  if (selected) {
    const count = first.agents.filter(({ name }) => votes.get(name)?.approve === true).length;
    voteSummary.textContent = "第 " + selected.round + " 轮 · " + count + "/" + first.agents.length + " 位同意";
    voteList.replaceChildren(...first.agents.map(({ name }) => {
      const vote = votes.get(name);
      const row = element("li");
      const badge = element("span", vote ? vote.approve ? "同意" : "异议" : "未投票", "badge");
      badge.dataset.state = vote ? vote.approve ? "done" : "error" : "idle";
      row.append(element("strong", name), badge);
      if (vote?.reason) row.append(element("p", vote.reason));
      return row;
    }));
  }
  byId("plan-panel").hidden = !plan && !finished?.error;
  byId("plan-id").textContent = plan?.plan_id ? "版本 " + plan.plan_id.slice(0, 12) : "";
  prose(plan?.plan, byId("plan"));
  byId("plan-title").textContent = agreed ? "已达成的方案" : plan ? "候选方案与投票" : "运行结果";
  const needsApproval = run.status === "awaiting_approval" && pending && agreed;
  byId("approve-form").hidden = !needsApproval;
  byId("approve-button").disabled = !needsApproval || app.sending;
  app.approvalExpires = needsApproval ? pending.expires_at : null;
  if (needsApproval) {
    const choices = pending.candidates.map((name) => [name, name]);
    setOptions(byId("executor"), choices.length === 1 ? choices : [["", "选择执行者"], ...choices]);
  }
  updateApprovalClock();
  byId("approval-message").textContent = finished?.error || app.feedback || (executor ? "执行 Agent：" + executor : "");
}

function renderRun(data) {
  app.data = data;
  const { run, events } = data;
  const first = events[0];
  const finished = events.findLast((event) => event.kind === "finished");
  const approved = events.findLast((event) => event.kind === "approved");
  const execution = events.findLast((event) => event.kind === "request" && event.phase === "execute");
  const executor = approved?.executor || finished?.executor || execution?.agent;
  const { latest, turns } = conversation(events);
  byId("empty").hidden = true;
  byId("run").hidden = false;
  byId("run-title").textContent = run.title;
  byId("run-time").textContent = "开始于 " + dateFormat.format(new Date(run.started_at));
  byId("status").textContent = status[run.status] || run.status;
  byId("status").dataset.state = run.status;
  byId("run-summary").textContent = runSummary(run, turns, finished);
  const failure = turns.at(-1);
  const failedProvider = first.agents.find(({ name }) => name === failure?.request.agent)?.provider;
  const failureText = failure?.outcome?.error || finished?.error || "";
  const recovery = byId("recovery-note");
  recovery.hidden = run.status !== "error" || !Object.hasOwn(loginGuidance, failedProvider) ||
    !(/登录或鉴权失败|CLI exited with code/.test(failureText) ||
      (failedProvider === "opencode" && failureText.endsWith("invalid response")));
  showLoginGuidance(recovery, recovery.hidden ? null : failedProvider);
  byId("export-link").href = "/api/runs/" + encodeURIComponent(run.id) + "/report.txt";
  byId("reuse-button").hidden = !(finished || run.status === "interrupted") ||
    first.agents.filter(({ provider }) => provider).length < 2;
  const stopButton = byId("stop-button");
  stopButton.hidden = !first.supports_stop || !["running", "awaiting_approval", "queued"].includes(run.status);
  stopButton.disabled = app.stopRun === run.id;
  const stopFeedback = byId("stop-feedback");
  stopFeedback.hidden = app.stopError?.id !== run.id || stopButton.hidden;
  stopFeedback.textContent = stopFeedback.hidden ? "" : app.stopError.message;
  byId("task-project").hidden = !first.project;
  byId("task-project").textContent = first.project || "";
  prose(first.task, byId("task"));
  renderSteps(events, run.status);
  setOptions(byId("agent-filter"), [["", "全部 Agent"], ...first.agents.map(({ name }) => [name, name])]);
  const turnsByStage = stageLabels.map(() => new Map());
  for (const turn of turns) {
    const { agent, phase: name } = turn.request;
    if (!phase[name]) continue;
    if (name === "revise") turnsByStage[1].clear();
    if (name === "execute") turnsByStage[3].clear();
    turnsByStage[phase[name][1] - 1].set(agent, turn);
  }
  const context = { mode: first.mode, executor, tracksVotes: events.some((event) => event.kind === "plan_round") };
  byId("agents").replaceChildren(...first.agents.map((agent) => {
    const { name, provider, review, model } = agent;
    const row = element("div", undefined, "agent");
    const info = element("div", undefined, "agent-title");
    const role = executor === name ? "执行者" : review ? "可审查" : "讨论与投票";
    const nameBlock = element("div");
    nameBlock.append(element("strong", name));
    if (provider && providerNames[provider] !== name) {
      nameBlock.append(document.createElement("br"), element("small", providerNames[provider] || provider));
    }
    nameBlock.append(element("small", [role, model || (provider ? "默认模型" : "")].filter(Boolean).join(" · "), "agent-note"));
    const [state, label] = agentActivity(latest.get(name), run.status);
    const badge = element("span", label, "badge activity");
    badge.dataset.state = state;
    info.append(nameBlock, badge);
    const detail = element("div", undefined, "agent-detail");
    detail.append(info, agentStages(agent, run, turnsByStage, context));
    row.append(element("span", name.slice(0, 1).toUpperCase(), "avatar"), detail);
    return row;
  }));
  renderPlan(data);
  renderMessages();
}

async function refresh() {
  if (app.busy) return;
  app.busy = true;
  try {
    const data = await api("/api/runs");
    const runs = data.runs;
    app.token = data.token;
    if (app.next && runs.some((run) => run.id === app.next)) {
      app.active = app.next;
      app.next = null;
      app.data = null;
      app.detail = "";
      app.feedback = "";
      byId("start-feedback").hidden = true;
      byId("phase-filter").value = "";
      byId("agent-filter").value = "";
    }
    if (!runs.some((run) => run.id === app.active)) app.active = runs[0]?.id || null;
    const index = JSON.stringify([app.active, runs]);
    if (index !== app.index) {
      app.index = index;
      app.projects = [...new Set(runs.filter((run) => !run.id.startsWith("demo-") && run.project)
        .map((run) => run.project))].slice(0, 10);
      renderHistory(runs);
    }
    if (app.active) {
      const id = app.active;
      const detail = await api("/api/runs/" + encodeURIComponent(id));
      const signature = JSON.stringify([detail.run, detail.events.length, detail.events.at(-1)]);
      if (id === app.active && signature !== app.detail) {
        app.detail = signature;
        renderRun(detail);
      }
    } else {
      byId("run").hidden = true;
      byId("empty").hidden = false;
    }
    byId("connection").textContent = "实时更新";
    byId("connection").dataset.live = "true";
  } catch {
    byId("connection").textContent = "连接中断，正在重试";
    byId("connection").dataset.live = "false";
  } finally {
    app.busy = false;
  }
}

byId("approve-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (app.sending || app.stopRun === app.active || byId("approve-form").hidden || byId("approve-button").disabled
    || app.data?.run.status !== "awaiting_approval") return;
  const pending = app.data.events.findLast((entry) => entry.kind === "approval_required");
  const executor = byId("executor").value;
  if (!executor || !pending.candidates.includes(executor)) return;
  const id = app.active;
  const button = byId("approve-button");
  app.sending = true;
  button.disabled = true;
  let accepted = false;
  try {
    await api("/api/runs/" + encodeURIComponent(id) + "/approve", {
      method: "POST", headers: { "Content-Type": "application/json", "X-Accord-Token": app.token },
      body: JSON.stringify({ plan_id: pending.plan_id, executor }),
    });
    accepted = true;
    if (id === app.active) app.feedback = "已批准 " + executor + " 执行。";
  } catch (error) {
    if (id === app.active) app.feedback = error.message;
  } finally {
    app.sending = false;
    if (id === app.active) {
      button.disabled = accepted;
      byId("approval-message").textContent = app.feedback;
    }
    refresh();
  }
});

const stopDialog = byId("stop-dialog");
byId("stop-button").addEventListener("click", () => {
  const request = app.data.events.findLast((entry) => entry.kind === "request");
  const detail = ["execute", "review"].includes(request?.phase) ? "已经写入项目的变更会保留。" : "";
  byId("stop-detail").textContent = "正在进行的调用会先收尾，已收到的回复会保留。" + detail;
  stopDialog.showModal();
});

byId("cancel-stop").addEventListener("click", () => stopDialog.close());
byId("confirm-stop").addEventListener("click", async () => {
  stopDialog.close();
  const id = app.active;
  const button = byId("stop-button");
  if (!id || button.hidden || button.disabled) return;
  app.stopRun = id;
  app.stopError = null;
  button.disabled = true;
  byId("stop-feedback").hidden = true;
  let accepted = false;
  try {
    await api("/api/runs/" + encodeURIComponent(id) + "/stop", {
      method: "POST", headers: { "X-Accord-Token": app.token },
    });
    accepted = true;
  } catch (error) {
    app.stopError = { id, message: error.message };
  } finally {
    app.stopRun = null;
    if (id === app.active) {
      button.disabled = accepted;
      if (accepted) {
        byId("approve-form").hidden = true;
        byId("run-summary").textContent = "停止请求已提交，正在等待协作结束。";
      } else {
        byId("stop-feedback").textContent = app.stopError.message;
        byId("stop-feedback").hidden = false;
      }
    }
    refresh();
  }
});

byId("close-providers").addEventListener("click", () => byId("providers-dialog").close());

byId("demo-button").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  if (button.disabled) return;
  const notice = byId("start-feedback");
  button.disabled = true;
  notice.textContent = "正在启动离线演示…";
  notice.hidden = false;
  try {
    if (!app.token) app.token = (await api("/api/runs")).token;
    const run = await api("/api/demo", { method: "POST", headers: { "X-Accord-Token": app.token } });
    app.next = run.id;
    refresh();
  } catch (error) {
    notice.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

function selectedProviders() {
  return [...byId("provider-list").querySelectorAll('input[type="checkbox"]:checked')];
}

function updateLaunch() {
  const selections = selectedProviders();
  const canReview = selections.filter((input) => input.dataset.review === "true").length;
  byId("launch-button").disabled = app.launching || byId("scan-providers").disabled || selections.length < 2;
  byId("launch-execute").disabled = canReview < 2;
  byId("launch-mode").hidden = canReview < 2;
  if (!app.launching) {
    const count = "已选 " + selections.length + " 个 Agent。";
    byId("launch-message").textContent = selections.length < 2
      ? count + "请选择至少两个。"
      : canReview < 2 ? count + "本次只讨论和投票。拍板执行需要至少两个能检查项目的 Agent。" : count;
  }
}

function addModelList(field, id, label, model) {
  const load = element("button", "读取模型列表", "secondary");
  load.type = "button";
  load.setAttribute("aria-label", "读取 " + label + " 模型列表");
  const search = element("input");
  search.type = "search";
  search.hidden = true;
  search.placeholder = "按服务商或模型名称筛选";
  search.setAttribute("aria-label", "筛选 " + label + " 模型");
  const choices = element("select");
  choices.hidden = true;
  choices.setAttribute("aria-label", "从列表选择 " + label + " 模型");
  const note = element("small");
  note.setAttribute("role", "status");
  note.hidden = true;
  let models = [];
  const filterModels = () => {
    const keyword = search.value.trim().toLowerCase();
    const matches = keyword ? models.filter((item) => item.toLowerCase().includes(keyword)) : models;
    setOptions(choices, [["", "选择模型"], ...matches.map((item) => [item, item])]);
    choices.options[0].disabled = true;
    choices.value = matches.includes(model.value) ? model.value : "";
    choices.hidden = matches.length === 0;
    note.textContent = keyword ? (matches.length ? "匹配 " + matches.length + " / " + models.length + " 个模型。"
      : "没有匹配的模型。请换一个关键词，或直接填写模型 ID。")
      : "找到 " + models.length + " 个模型 ID。账户权限由服务商确认。";
  };
  search.addEventListener("input", filterModels);
  choices.addEventListener("change", () => {
    model.value = choices.value;
    app.models.set(id, model.value);
  });
  load.addEventListener("click", async () => {
    load.disabled = true;
    note.hidden = false;
    note.textContent = "正在读取…";
    try {
      if (!app.token) app.token = (await api("/api/runs")).token;
      ({ models } = await api("/api/models/" + id, {
        method: "POST", headers: { "X-Accord-Token": app.token },
      }));
      search.hidden = models.length === 0;
      if (models.length) {
        filterModels();
      } else {
        choices.hidden = true;
        note.textContent = "CLI 没有列出模型，可以继续手填模型 ID。";
      }
    } catch (error) {
      note.textContent = error.message;
    } finally {
      load.disabled = false;
    }
  });
  model.addEventListener("input", () => {
    const selected = [...choices.options].find((option) => option.value === model.value);
    choices.value = selected?.value || "";
  });
  field.append(load, search, choices, note);
}

function openLaunch(previous = null) {
  const checked = new Set(selectedProviders().map((input) => input.value));
  if (previous || app.reuse) {
    byId("launch-form").reset();
    checked.clear();
    app.models.clear();
  }
  if (previous) {
    byId("launch-title").value = previous.title;
    byId("launch-task").value = previous.task;
    byId("launch-project").value = previous.project || "";
    byId("launch-execute").checked = ["human", "automatic"].includes(previous.mode);
    for (const { provider, model } of previous.agents) {
      if (!provider) continue;
      checked.add(provider);
      if (model) app.models.set(provider, model);
    }
  }
  app.reuse = previous;
  app.launchSelection = checked;
  byId("providers-title").textContent = previous ? "沿用设置再讨论" : "新建协作";
  byId("reuse-note").hidden = true;
  byId("provider-list").replaceChildren();
  updateLaunch();
  byId("recent-projects").hidden = true;
  byId("providers-dialog").showModal();
  scanLaunch();
}

async function scanLaunch() {
  const previous = app.reuse;
  const dialog = byId("providers-dialog");
  const scan = ++app.scan;
  const button = byId("scan-providers");
  const notice = byId("scan-status");
  const list = byId("provider-list");
  button.disabled = true;
  updateLaunch();
  notice.textContent = "正在检查本机入口…";
  notice.hidden = false;
  try {
    const { providers, project } = await api("/api/providers");
    if (scan !== app.scan || !dialog.open) return;
    const checked = app.launchSelection;
    const recent = byId("recent-projects");
    const folders = app.projects.map((path) => [path, path]);
    if (project && !app.projects.includes(project)) folders.push([project, "看板启动目录 · " + project]);
    setOptions(recent, [["", "选择最近项目或手动填写"], ...folders]);
    const projectInput = byId("launch-project").value;
    recent.value = folders.some(([path]) => path === projectInput) ? projectInput : "";
    recent.hidden = !folders.length;
    const ordered = previous ? [
      ...[...checked].map((id) => providers.find((item) => item.id === id)).filter(Boolean),
      ...providers.filter(({ id }) => !checked.has(id)),
    ] : providers;
    const unavailable = previous?.agents.filter(({ provider }) => checked.has(provider) &&
      !providers.some((item) => item.id === provider && item.available));
    if (previous) {
      const note = byId("reuse-note");
      const notes = ["检查任务和接入设置后，再点击「开始讨论」。"];
      if (!previous.project) notes.push("这条旧记录没有保存项目目录，请重新填写。");
      if (unavailable.length) notes.push("暂不可选：" + unavailable.map(({ name }) => name).join("、") + "。");
      note.textContent = notes.join("");
      note.hidden = false;
    }
    list.replaceChildren(...ordered.map(({ id, label, available, review, source, model_list: hasModels, model_required: required }) => {
      const card = element("div", undefined, "provider-card");
      const row = element("label", undefined, "provider-choice");
      const input = element("input");
      input.type = "checkbox";
      input.value = id;
      input.disabled = !available;
      input.checked = available && checked.has(id);
      input.dataset.review = String(review);
      const info = element("span");
      info.append(element("strong", label),
        element("small", available ? source + " · " + (review ? "可执行和审查" : "讨论与投票") : source));
      row.append(input, info);
      card.append(row);
      if (!available && id === "qoder-cn") {
        const setup = element("a", "Qoder CN 官方 CLI 安装说明", "provider-help");
        setup.href = "https://qoder.cn/cli";
        setup.target = "_blank";
        setup.rel = "noopener noreferrer";
        card.append(setup);
      }
      if (available) {
        const field = element("div", undefined, "provider-model");
        const modelLabel = element("label");
        modelLabel.append(element("span", required ? "模型 ID 或 Endpoint ID（必填）" : "模型 ID（留空用默认）"));
        const model = element("input");
        model.type = "text";
        model.setAttribute("aria-label", label + " 模型 ID" + (required ? " 或 Endpoint ID" : ""));
        model.placeholder = id === "opencode" ? "例如 provider/model" : "";
        model.maxLength = 160;
        model.spellcheck = false;
        model.autocomplete = "off";
        model.required = Boolean(required);
        model.value = app.models.get(id) || "";
        model.addEventListener("input", () => app.models.set(id, model.value));
        modelLabel.append(model);
        field.append(modelLabel);
        if (hasModels) addModelList(field, id, label, model);
        card.append(field);
        if (loginGuidance[id]) {
          const login = element("small", undefined, "model-login");
          showLoginGuidance(login, id);
          field.append(login);
        }
        const syncModel = () => {
          if (input.checked) checked.add(id);
          else checked.delete(id);
          field.hidden = !input.checked;
          model.disabled = !input.checked;
          updateLaunch();
        };
        input.addEventListener("change", syncModel);
        field.hidden = !input.checked;
        model.disabled = !input.checked;
      }
      return card;
    }));
    notice.textContent = "找到 " + providers.filter(({ available }) => available).length + " 个可调用入口。";
  } catch {
    if (scan === app.scan && dialog.open) notice.textContent = "暂时无法读取接入状态，可以重新扫描。";
  } finally {
    if (scan === app.scan) {
      button.disabled = false;
      updateLaunch();
    }
  }
}

byId("providers-button").addEventListener("click", () => openLaunch());
byId("scan-providers").addEventListener("click", () => scanLaunch());
byId("recent-projects").addEventListener("change", (event) => {
  if (event.target.value) byId("launch-project").value = event.target.value;
});
byId("launch-project").addEventListener("input", () => { byId("recent-projects").value = ""; });
byId("reuse-button").addEventListener("click", () => {
  if (app.data?.run.id === app.active) openLaunch(app.data.events[0]);
});

byId("launch-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const providers = selectedProviders().map((input) => input.value);
  if (byId("launch-button").disabled || providers.length < 2) return;
  app.launching = true;
  byId("launch-button").disabled = true;
  byId("launch-message").textContent = "正在启动本机任务…";
  const mode = byId("launch-execute");
  let failed = "";
  try {
    if (!app.token) app.token = (await api("/api/runs")).token;
    const run = await api("/api/runs", {
      method: "POST", headers: { "Content-Type": "application/json", "X-Accord-Token": app.token },
      body: JSON.stringify({
        providers, execute: mode.checked && !mode.disabled,
        models: Object.fromEntries(providers.map((id) => [id, app.models.get(id)?.trim()]).filter(([, model]) => model)),
        title: byId("launch-title").value, project: byId("launch-project").value, task: byId("launch-task").value,
      }),
    });
    app.next = run.id;
    byId("start-feedback").textContent = "任务已提交，等待协作进程启动…";
    byId("start-feedback").hidden = false;
    byId("providers-dialog").close();
    byId("launch-form").reset();
    byId("provider-list").replaceChildren();
    app.models.clear();
    app.reuse = false;
    refresh();
  } catch (error) {
    failed = error.message;
  } finally {
    app.launching = false;
    updateLaunch();
    if (failed) byId("launch-message").textContent = failed;
  }
});

setOptions(byId("phase-filter"), [["", "全部阶段"], ...stageLabels.map((label, index) => [String(index + 1), label])]);
byId("phase-filter").addEventListener("change", renderMessages);
byId("agent-filter").addEventListener("change", renderMessages);
byId("round-select").addEventListener("change", () => { if (app.data) renderPlan(app.data); });
refresh();
setInterval(refresh, 1200);
setInterval(updateApprovalClock, 1000);
