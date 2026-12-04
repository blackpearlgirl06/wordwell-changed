import { ApiError, post, request } from "./api.js?v=accounts-1";

const app = document.querySelector("#app");
const toast = document.querySelector("#toast");
let classPath;
const modes = { homework: "Homework", personal: "Personal" };
let user;
let mode = preference("wordwell.mode") === "personal" ? "personal" : "homework";
let view;
let content;
let version = 0;
let toastTimer;
let popover;
let marker;
let scrollKey;
let bookmark;
const entryPaths = { landing: "/", login: "/login", register: "/register", role: "/register" };
const endedMessage = "Your session ended. Please sign in again.";
const pendingLogout = "wordwell.pending-logout";

const labels = { home: "Overview", words: "My vocabulary", reading: "Read & learn", progress: "My progress", class: "Class", ranking: "Leaderboard" };
const navIcons = { home: "⌂", words: "▤", reading: "◇", progress: "▥", class: "▤", ranking: "☆" };
const stages = [
  { name: "Learning", icon: "◷", group: ["learning", "recognized"], detail: "Words in progress" },
  { name: "Recall", icon: "↻", group: ["recalled"], detail: "Words you can recall" },
  { name: "Mastered", icon: "✓", group: ["mastered"], detail: "Words you’ve learned" },
];

if ("scrollRestoration" in history) history.scrollRestoration = "manual";

function preference(key, value) {
  try {
    if (value === null) localStorage.removeItem(key);
    else if (value !== undefined) localStorage.setItem(key, value);
    else return localStorage.getItem(key);
  } catch {}
}

function visibleChildren(children) {
  return children.flat(Infinity).filter(child => child !== null && child !== undefined && typeof child !== "boolean");
}

function node(tag, properties = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(properties)) {
    if (value === undefined || value === null) continue;
    if (name === "className") element.className = value;
    else if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else if (name in element && typeof value === "boolean") element[name] = value;
    else element.setAttribute(name, value);
  }
  element.append(...visibleChildren(children));
  return element;
}

function button(label, action, style = "secondary", properties = {}) {
  return node("button", { type: "button", className: "button " + style, onclick: action, ...properties }, label);
}

function brand() {
  return node("a", { className: "brand", href: "/", "aria-label": "Wordwell home", onclick(event) {
    event.preventDefault();
    if (!user) navigate("landing");
    else navigate(user.role === "teacher" ? "class" : "home");
  } }, node("span", { className: "brand-mark", "aria-hidden": "true" }, "✳︎"), "wordwell.");
}

function heading(title, description, label) {
  return node("div", { className: "heading" },
    label && node("p", { className: "eyebrow" }, label), node("h1", {}, title),
    description && node("p", {}, description));
}

function panel(...children) { return node("div", { className: "panel panel-stack" }, children); }
function feedback(message, error = false) {
  return node("p", { className: error ? "feedback error-feedback" : "feedback", role: error ? "alert" : "status" }, message);
}
function chips(words = [], visibleWords) {
  return node("div", { className: "chips", "aria-label": "Focus words" },
    words.map((word) => {
      const lemma = typeof word === "string" ? word : word.lemma;
      const missing = visibleWords && !visibleWords.has(lemma);
      return node("span", { className: missing ? "chip neutral" : "chip" }, lemma,
        missing ? " · still in focus" : "");
    }));
}
function path(id) { return encodeURIComponent(String(id)); }
function capital(value) { return value ? value.charAt(0).toUpperCase() + value.slice(1) : ""; }

function notify(error) {
  if (error.name === "AbortError") return;
  toast.textContent = error.message;
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.hidden = true; }, 5500);
}

async function act(control, callback, onError = notify) {
  if (control.disabled) return;
  control.disabled = true;
  const current = version;
  try {
    const result = await callback();
    if (current === version && typeof result === "function") result();
  } catch (error) {
    if (current === version) onError(error);
  } finally {
    control.disabled = false;
  }
}

function closeGloss(refocus = false) {
  if (!popover) return;
  popover.remove();
  popover = undefined;
  marker?.setAttribute("aria-expanded", "false");
  if (refocus) marker?.focus();
  marker = undefined;
}

function shell(page) {
  const studentNav = ["home", "words", "reading", "progress", "ranking"];
  const teacherNav = ["class", "ranking"];
  const nav = user && node("nav", { className: "nav", "aria-label": "Main navigation" },
    (user.role === "teacher" ? teacherNav : studentNav).map((screen) => button(
      [node("span", { className: "nav-icon", "aria-hidden": "true" }, navIcons[screen]), labels[screen]],
      () => navigate(screen), "", { "aria-current": page === screen ? "page" : null },
    )));
  const controls = user && node("div", { className: "profile-controls" },
    node("div", { className: "profile" }, node("span", { className: "avatar", "aria-hidden": "true" }, user.name.slice(0, 2).toUpperCase()),
      node("span", {}, node("strong", { className: "profile-name" }, user.name), node("small", {}, capital(user.role)))),
    button("Sign out", (event) => act(event.currentTarget, signOut), "switch"));
  const entryNav = !user && node("div", { className: "entry-nav" },
    page === "login" ? publicLink("Create account", "register") : publicLink("Log in", "login"));
  const top = page !== "landing" && node("header", { className: "top" },
    node("div", { className: "top-inner" }, brand(), nav, controls, entryNav));
  content = node("main", { id: "content", className: "content", tabindex: "-1" });
  const workspace = node("div", { className: "workspace" }, user && node("div", { className: "workspace-path" },
    "Your workspace / ", node("strong", {}, labels[page])), content);
  app.classList.toggle("signed-in", Boolean(user));
  app.classList.toggle("landing-root", page === "landing");
  app.replaceChildren(...visibleChildren([top, workspace]));
  document.title = "Wordwell · " + (user ? user.name : "Read and learn");
}

function display(...children) {
  closeGloss();
  scrollKey = undefined;
  clearTimeout(bookmark?.timer);
  bookmark = undefined;
  content.replaceChildren(...visibleChildren(children));
}

function atTop() {
  window.scrollTo(0, 0);
  content.querySelector("h1")?.setAttribute("tabindex", "-1");
  content.querySelector("h1")?.focus({ preventScroll: true });
}

function restoreScroll(kind, id) {
  const key = "wordwell.scroll." + user.id + "." + kind + "." + id;
  scrollKey = key;
  const position = Number(preference(key));
  if (position > 0) requestAnimationFrame(() => {
    if (scrollKey === key) window.scrollTo(0, position);
  });
}

function readingPosition() {
  if (!bookmark) return;
  const parts = bookmark.parts;
  const line = Math.min(165, Math.round(window.innerHeight * .27));
  const index = parts.findIndex((paragraph) => paragraph.getBoundingClientRect().bottom > line);
  const paragraph = index < 0 ? parts.length - 1 : index;
  const bounds = parts[paragraph].getBoundingClientRect();
  const fraction = Math.round(Math.max(0, Math.min(1, (line - bounds.top) / bounds.height)) * 1000) / 1000;
  return { reading_id: bookmark.readingId, paragraph, fraction };
}

async function saveScroll(keepalive = false) {
  if (scrollKey) preference(scrollKey, String(window.scrollY));
  if (!bookmark || bookmark.restoring) return;
  const current = bookmark;
  clearTimeout(current.timer);
  const position = readingPosition();
  const key = `${position.paragraph}:${position.fraction}`;
  if (key === current.saved) return;
  if (current.pending && !keepalive) {
    await current.pending;
    if (bookmark !== current || key === current.saved) return;
  }
  const write = request("/plans/" + path(current.planId) + "/position", { method: "PUT", body: position, keepalive })
    .then(() => { current.saved = key; }, () => {});
  current.pending = write;
  await write;
  if (current.pending === write) current.pending = undefined;
}

window.addEventListener("scroll", () => {
  if (!bookmark || bookmark.restoring) return;
  const { paragraph, fraction } = readingPosition();
  bookmark.meter.value = Math.round((paragraph + fraction) / bookmark.parts.length * 100);
  clearTimeout(bookmark.timer);
  bookmark.timer = setTimeout(saveScroll, 350);
}, { passive: true });
window.addEventListener("pagehide", () => saveScroll(true));
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") saveScroll(true);
});

function setUser(selected) {
  user = selected;
  mode = preference("wordwell.mode." + user.id) === "personal" ? "personal" : "homework";
  classPath = selected.classroom ? "/classes/" + path(selected.classroom.id) : undefined;
}

function chooseMode(value) {
  mode = value;
  preference("wordwell.mode." + user.id, mode);
}

function publicLink(label, page, style = "secondary") {
  return node("a", { href: entryPaths[page], className: "button " + style, onclick(event) {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(page);
  } }, label);
}

function landing() {
  display(node("div", { className: "landing" },
    node("section", { className: "landing-intro" },
      brand(),
      node("div", { className: "landing-story" },
        node("p", { className: "eyebrow" }, "Read. Remember. Grow."),
        node("h2", {}, "Every word ", node("em", {}, "has a story.")),
        node("p", {}, "Build your vocabulary through the things you want to read.")),
      node("article", { className: "landing-sample", "aria-label": "Sample vocabulary passage" },
        node("span", { className: "chip" }, "Sample reading"),
        node("h3", {}, "The power of small habits"),
        node("p", {}, "Small habits can have a ", node("mark", {}, "significant"),
          " impact. A simple ", node("mark", {}, "approach"), " can help us grow every day."))),
    node("section", { className: "landing-welcome" },
      node("div", { className: "landing-login" }, node("span", {}, "Already a member?"), publicLink("Log in", "login")),
      node("div", { className: "landing-copy" },
        heading("Learn naturally. Remember more.", "Explore English through real articles and build vocabulary you can use."),
        node("ul", { className: "landing-benefits" }, ["Read what interests you", "Learn words in context", "Review words as you go"]
          .map(text => node("li", {}, node("span", { "aria-hidden": "true" }, "✓"), text))),
        publicLink("Get started", "register", "primary"),
        demoPanel()))));
}

function demoPanel() {
  const panel = node("div", { className: "landing-demo", hidden: true });
  request("/auth/demo-accounts").then((data) => {
    if (!data?.enabled || !data.accounts.length) return;
    panel.hidden = false;
    panel.replaceChildren(
      node("p", { className: "eyebrow" }, "Try the demo"),
      node("div", { className: "demo-accounts" }, data.accounts.map((account) =>
        node("button", { type: "button", className: "demo-account", onclick(event) {
          act(event.currentTarget, async () => {
            const profile = await post("/auth/demo-login/" + path(account.key));
            await enterAccount(profile);
          });
        } },
        node("span", { className: "avatar", "aria-hidden": "true" }, account.name.slice(0, 2).toUpperCase()),
        node("span", {}, node("strong", {}, account.name), node("small", {}, capital(account.role) + " · " + account.about))))));
  }).catch(() => {});
  return panel;
}

function passwordField(label, name, register) {
  const id = "account-" + name;
  const input = node("input", { id, name, type: "password", autocomplete: register ? "new-password" : "current-password",
    required: true, minlength: register ? 8 : undefined, maxlength: 128, "aria-describedby": register && name === "password" ? "password-hint" : undefined });
  const toggle = button("Show", () => {
    const reveal = input.type === "password";
    input.type = reveal ? "text" : "password";
    toggle.textContent = reveal ? "Hide" : "Show";
    toggle.setAttribute("aria-pressed", String(reveal));
  }, "password-toggle", { "aria-label": "Show " + label.toLowerCase(), "aria-controls": id, "aria-pressed": "false" });
  return { input, field: node("div", { className: "field" }, node("label", { for: id }, label),
    node("div", { className: "password-entry" }, input, toggle),
    register && name === "password" && node("small", { id: "password-hint" }, "Use at least 8 characters.")) };
}

function formMessage() {
  const area = node("div", { className: "auth-message", "aria-live": "polite" });
  return { area, show: error => area.replaceChildren(...(error ? [feedback(error.message, true)] : [])) };
}

function enterAccount(account) {
  preference(pendingLogout, null);
  setUser(account);
  const routes = user.role === "teacher" ? ["class", "ranking"] : ["home", "reading", "words", "progress", "ranking"];
  const previous = preference("wordwell.view." + user.id);
  const page = routes.includes(previous) ? previous : routes[0];
  return navigate(page, { resumeMode: page === "reading", replace: true });
}

function accountForm(current, register, notice, draft) {
  const name = node("input", { name: "name", maxlength: 80, autocomplete: "name", required: true, value: draft?.name ?? "" });
  const email = node("input", { name: "email", type: "email", autocomplete: register ? "email" : "username", required: true, maxlength: 254, value: draft?.email ?? "" });
  const password = passwordField("Password", "password", register);
  const confirm = register && passwordField("Confirm password", "confirm_password", true);
  if (draft) {
    password.input.value = draft.password;
    confirm.input.value = draft.password;
  }
  const message = formMessage();
  const submit = node("button", { type: "submit", className: "button primary" }, register ? "Continue" : "Log in");
  const form = node("form", { className: "panel panel-stack auth-card", oninput: () => message.show(), onsubmit(event) {
    event.preventDefault();
    const credentials = { email: email.value.trim(), password: password.input.value };
    if (register) {
      if (password.input.value !== confirm.input.value) {
        message.show(new Error("Passwords don’t match."));
        confirm.input.focus();
        return;
      }
      navigate("role", { draft: { ...credentials, name: name.value.trim() } });
    } else {
      act(submit, async () => {
        const account = await post("/auth/login", credentials);
        if (current === version) await enterAccount(account);
      }, message.show);
    }
  } },
  heading(register ? "Create your account" : "Log in to Wordwell", register ? "Enter your details to get started." : "Pick up where you left off."),
  notice && feedback(notice),
  register && node("label", { className: "field" }, "Full name", name),
  node("label", { className: "field" }, "Email address", email),
  password.field, register && confirm.field, message.area, submit,
  node("p", { className: "entry-switch" }, register ? "Already have an account? " : "New to Wordwell? ",
    publicLink(register ? "Log in" : "Create account", register ? "login" : "register", "text-button")));
  display(node("div", { className: "auth-layout" }, publicLink("← Back", "landing", "text-button"), form,
    !register && demoPanel()));
  atTop();
}

function chooseRole(current, draft) {
  if (!draft) return navigate("register", { replace: true });
  const message = formMessage();
  const code = node("input", { name: "teacher_code", autocomplete: "off", maxlength: 32 });
  const codeField = node("label", { className: "field enrollment-field", hidden: true }, "Teacher code (optional)", code);
  const submit = node("button", { type: "submit", className: "button primary", disabled: true }, "Create account");
  const options = [
    ["student", "Student", "◇", "Join your classroom and practice teacher-assigned words."],
    ["teacher", "Teacher", "▤", "Create a classroom, assign words, and see student progress."],
  ];
  const roleCards = node("fieldset", { className: "role-options", onchange(event) {
    codeField.hidden = event.target.value !== "student";
    submit.disabled = false;
    message.show();
  } }, node("legend", { className: "visually-hidden" }, "Account role"), options.map(([value, label, icon, description]) =>
    node("label", { className: "role-card" },
      node("input", { type: "radio", name: "role", value, required: true }),
      node("span", { className: "role-icon", "aria-hidden": "true" }, icon),
      node("strong", {}, label), node("small", {}, description))));
  const form = node("form", { className: "role-form", onsubmit(event) {
    event.preventDefault();
    const role = new FormData(form).get("role");
    act(submit, async () => {
      const account = await post("/auth/register", { ...draft, role, teacher_code: role === "student" ? code.value.trim() : "" });
      if (current === version) await enterAccount(account);
    }, message.show);
  } }, heading("How will you use Wordwell?", "Choose the option that best describes you."),
  roleCards, codeField, message.area, submit);
  code.addEventListener("input", () => message.show());
  display(node("div", { className: "role-layout" },
    button("← Back", () => navigate("register", { draft }), "text-button"), form));
  atTop();
}

function endSession(notice) {
  clearTimeout(bookmark?.timer);
  bookmark = undefined;
  scrollKey = undefined;
  closeGloss();
  user = undefined;
  classPath = undefined;
  return navigate("login", { notice, replace: true });
}

async function signOut() {
  await saveScroll();
  try {
    await request("/auth/logout", { method: "POST", signal: AbortSignal.timeout(5000) });
    preference(pendingLogout, null);
    await endSession();
  } catch {
    preference(pendingLogout, "1");
    await endSession("You’ve left this workspace. Wordwell will finish signing you out when it can reconnect.");
  }
}

window.addEventListener("wordwell:session-ended", () => {
  if (user) endSession(endedMessage);
});

function modeControls(chosen) {
  return node("div", { className: "grid two", "aria-label": "Study mode" },
    Object.entries(modes).map(([value, label]) => node("button", {
      type: "button", className: "panel card-button", "aria-pressed": mode === value,
      onclick() {
        chooseMode(value);
        chosen();
      },
    }, node("span", {}, node("strong", {}, label), node("small", {}, value === "homework"
      ? (user.classroom ? "Practice the words your teacher assigned." : "Unlock with a teacher code.") : "Practice words from your personal list.")),
    node("span", { className: "arrow", "aria-hidden": "true" }, "→"))));
}

async function overview(current) {
  const [words, progress] = await Promise.all([request("/me/words"), request("/me/progress")]);
  if (current !== version) return;
  const mastered = words.filter((word) => word.status === "mastered").length;
  const mastery = words.length ? Math.round(100 * mastered / words.length) : 0;
  const articles = progress.homework.articles + progress.personal.articles;
  display(heading("Welcome, " + user.name + ".", articles ? `${articles} ${articles === 1 ? "article" : "articles"} finished.` : "Ready for your first reading?"),
    node("section", { className: "hero dashboard-hero" },
      node("div", { className: "hero-copy" }, node("p", { className: "eyebrow" }, "Your next reading"),
        node("h2", {}, "Every word ", node("em", {}, "has a story.")),
        node("p", {}, "Build your vocabulary through reading."),
        button(articles ? "Continue reading →" : "Start reading →", () => navigate("reading"), "primary")),
      node("div", { className: "hero-reading", "aria-hidden": "true" }, node("div", { className: "paper-stack" }))),
    node("section", { className: "section" },
      node("div", { className: "section-header" }, node("h2", {}, "Your learning journey"),
        button("View vocabulary →", () => navigate("words"), "text-button")),
      node("div", { className: "dashboard-summary" },
      node("div", {}, node("b", {}, "Your vocabulary"), node("p", {}, node("strong", {}, words.length), " words in your collection")),
      node("div", {}, node("label", { className: "mastery-label" }, node("span", {}, "Overall mastery"), node("b", {}, mastery + "%"),
        node("progress", { value: mastery, max: 100 })),
        node("small", {}, mastered + " of " + words.length + " words mastered"))),
      node("div", { className: "grid stage-cards" }, stages.map((stage) => node("div", { className: "panel stage-card" },
        stageLabel(stage), node("strong", { className: "stage-count" }, words.filter((word) => stage.group.includes(word.status)).length),
        node("small", {}, stage.detail))))));
}

function stageLabel(stage) {
  return node("span", { className: "stage-label " + stage.name.toLowerCase() },
    node("span", { className: "stage-icon", "aria-hidden": "true" }, stage.icon), stage.name);
}

async function progressPage(current) {
  const counts = await request("/me/progress");
  if (current !== version) return;
  display(heading("My progress", "Your reading and checks are saved for each mode."),
    node("div", { className: "grid two" }, Object.entries(modes).map(([key, name]) => panel(
      node("h2", {}, name), node("p", {}, counts[key].articles + " articles finished"),
      node("p", {}, counts[key].checks + " checks completed"),
      button("Open " + name, () => { chooseMode(key); navigate("reading", { resumeMode: true }); }),
    ))));
}

async function getPlan() {
  try {
    return await request("/plans/current?mode=" + path(mode));
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

async function learn(current, { resumeMode, focus } = {}) {
  if (focus) return showTopics(current, focus, { inspect: true });
  if (resumeMode) return selectMode(current);
  display(heading("Choose a study mode", "Start with your personal words or open your teacher’s assignments."),
    modeControls(() => navigate("reading", { resumeMode: true })));
}

async function selectMode(current) {
  if (mode === "homework" && !user.classroom) {
    const code = node("input", { name: "code", required: true, maxlength: "32", autocomplete: "off" });
    const submit = node("button", { type: "submit", className: "button primary" }, "Unlock Homework");
    const form = node("form", { className: "panel panel-stack", onsubmit(event) {
      event.preventDefault();
      act(submit, async () => {
        setUser(await post("/classes/join", { code: code.value }));
        await selectMode(current);
      });
    } }, node("label", { className: "field" }, "Teacher code", code), submit);
    display(heading("Unlock Homework", "Enter the code from your teacher to open your assignments."), form,
      button("Back to modes", () => navigate("reading")));
    return;
  }
  try {
    const plan = await getPlan();
    if (current !== version) return;
    if (plan?.state === "reading" || plan?.state === "quiz") await showPlan(plan,current);
    else if (plan?.rotation) showQuizResult(plan,null,current);
    else {
      const suggested = plan?.focus_words?.length ? plan.focus_words : (await request("/topics?mode=" + path(mode))).focus_words;
      if (current === version) await pickFocus(current, suggested);
    }
  } catch (error) { notify(error); }
}

async function pickFocus(current, initial = [], fromCheck = false) {
  const type = mode === "homework" ? "teacher" : "personal";
  const words = await request("/me/words?filter=" + type);
  if (current !== version) return;
  if (fromCheck && !words.some((word) => word.status !== "mastered" && !initial.includes(word.lemma))) {
    const message = mode === "homework"
      ? "There are no new homework words. Ask your teacher for another assignment, or add a word for Personal mode."
      : "There are no new focus words in your personal list. Add a word to start a new focus group.";
    return navigate("words", { wordNotice: message });
  }
  if (!words.length) {
    display(heading("Choose focus words", mode === "homework" ? "Your teacher hasn’t assigned any words yet." : "Add words to your personal vocabulary to start reading."),
      button("View vocabulary", () => navigate("words"), "primary"), button("Back to modes", () => navigate("reading")));
    return;
  }
  const selected = new Set(initial);
  const next = button("Find categories", (event) => act(event.currentTarget, () => showTopics(current,[...selected])),
    "primary", { disabled: !selected.size });
  const status = node("p", { role: "status" }, selected.size + " of 3 selected");
  const checks = words.map((word) => {
    const control = node("input", { type: "checkbox", checked: selected.has(word.lemma), onchange() {
      if (control.checked && selected.size === 3) {
        control.checked = false;
        status.textContent = "Choose up to three words. Uncheck one to make room.";
        return;
      }
      if (control.checked) selected.add(word.lemma);
      else selected.delete(word.lemma);
      next.disabled = !selected.size;
      status.textContent = selected.size + " of 3 selected";
    } });
    return node("label", { className: "option" }, control,
      node("span", { className: "focus-option-label" }, node("strong", {}, word.lemma),
        word.meaning && node("small", { lang: "ru" }, word.meaning)));
  });
  display(heading("Choose focus words", "Choose up to three words to find matching articles.", modes[mode]),
    node("div", { className: "panel panel-stack focus-panel" }, status,
      node("div", { className: "grid two focus-options" }, checks), next),
    button("Back to modes", () => navigate("reading")));
  atTop();
}

function rotationMessage(rotation) {
  if (!rotation) return null;
  if (rotation.removed && rotation.added) {
    return feedback("You recalled “" + rotation.removed + "”. Your next focus group adds “" + rotation.added + "”.");
  }
  return feedback(rotation.reason || "Keep practicing the same focus words.");
}

function missingWordsNotice(data) {
  const quoted = (words) => words.map((word) => "“" + word + "”").join(", ");
  const notFound = data.not_found_words ?? data.unmatched_words ?? [];
  const readAll = data.read_all_words ?? [];
  if (!notFound.length && !readAll.length) return null;
  const lines = [];
  if (notFound.length) lines.push("Sorry, no article was found for " + quoted(notFound)
    + (data.searched_online ? " in the library or online." : " in the library."));
  if (readAll.length) lines.push("You have already read every article for " + quoted(readAll) + ".");
  if (data.topics?.length) lines.push("You can still read with your other focus words, or change your focus words.");
  return node("div", { className: "panel missing-words", role: "status" }, lines.map((line) => node("p", {}, line)));
}

async function showTopics(current, focus, { inspect = false } = {}) {
  const selectedMode = mode;
  const query = new URLSearchParams({ mode: selectedMode });
  focus.forEach((word) => query.append("words",word));
  if (inspect) display(heading("Finding articles", "Looking for these words in the reading library."), chips(focus));
  const data = await request("/topics?" + query);
  if (current !== version) return;
  const pending = inspect && data.active_plan;
  display(heading("Choose a category", "Start with a category that has articles for your focus words.", modes[selectedMode]),
    chips(data.focus_words),
    missingWordsNotice(data),
    data.cycle_size > 0 && data.cycle_size < 3 && feedback(`This set has ${data.cycle_size} ${data.cycle_size === 1 ? "article" : "articles"} before the check.`),
    pending && panel(node("p", {}, "Finish your current set before starting another."),
      button("Resume current set", () => navigate("reading", { resumeMode: true }), "primary")),
    node("section", { className: "section", "aria-label": "Topics" }, data.topics?.length
      ? node("div", { className: "grid" }, data.topics.map((entry) =>
        node(pending ? "div" : "button", { type: pending ? undefined : "button", className: "panel card-button", onclick: pending ? undefined : function (event) {
          act(event.currentTarget, async () => {
            const plan = await post("/plans", { mode: selectedMode, topic: entry.topic, focus_words: focus });
            await showPlan(plan, current);
          });
        } },
        node("span", {}, node("strong", {}, entry.topic), node("small", {}, entry.count, entry.count === 1 ? " matching article" : " matching articles"),
          entry.words?.length > 0 && node("small", { className: "topic-words" }, "With: " + entry.words.join(", "))),
        !pending && node("span", { className: "arrow", "aria-hidden": "true" }, "→"))))
      : panel(node("h2", {}, "No articles to read yet"),
        node("p", {}, "Try another focus word. Your vocabulary is saved."),
        button("View my vocabulary", () => navigate("words"), "text-button"))),
    button("Change focus words", () => pickFocus(current,focus)));
  atTop();
}

async function showPlan(plan, current) {
  if (current !== version) return;
  if (plan.state === "quiz") {
    const quiz = plan.quiz?.items ? plan.quiz : await post("/plans/" + path(plan.id) + "/quiz");
    if (current === version) showQuiz(plan, quiz, current);
  } else if (plan.state === "reading" && plan.reading) {
    const reading = typeof plan.reading === "object" && plan.reading.paragraphs
      ? plan.reading
      : await request("/readings/" + path(plan.reading.id ?? plan.reading) + "?plan=" + path(plan.id));
    if (current === version) showReading(plan, reading, current);
  } else {
    if (plan.rotation) showQuizResult(plan,null,current);
    else await pickFocus(current,plan.focus_words);
  }
}

function originalLink(url) {
  try {
    const destination = new URL(url);
    if (!["https:", "http:"].includes(destination.protocol)) return null;
    return node("a", { href: destination.href, target: "_blank", rel: "noopener noreferrer" }, "Original article");
  } catch {
    return null;
  }
}

function wordsWithLookups(points, start, end, reading, paragraph) {
  const fragment = document.createDocumentFragment();
  const plain = points.slice(start, end).join("");
  const tokens = plain.matchAll(/\p{L}+(?:[’'-]\p{L}+)*/gu);
  let offset = 0;
  let characterOffset = start;
  for (const token of tokens) {
    const space = plain.slice(offset, token.index);
    characterOffset += Array.from(space).length;
    fragment.append(space);
    const word = token[0];
    const begin = characterOffset;
    characterOffset += Array.from(word).length;
    const finish = characterOffset;
    fragment.append(node("span", { className: "lookup-word", onclick(event) {
      if (window.getSelection()?.toString()) return;
      showGloss(event.currentTarget, word, () => post("/lookups", {
        reading_id: reading.id, paragraph, start: begin, end: finish,
      }), true);
    } }, word));
    offset = token.index + word.length;
  }
  fragment.append(plain.slice(offset));
  return fragment;
}

function readingParagraph(text, spans, reading, paragraph) {
  const p = node("p", { className: "article-paragraph", lang: "en" });
  const points = Array.from(text);
  let cursor = 0;
  for (const span of [...spans].sort((a, b) => a.start - b.start)) {
    if (span.start < cursor || span.end > points.length || span.start >= span.end) continue;
    p.append(wordsWithLookups(points, cursor, span.start, reading, paragraph));
    const word = points.slice(span.start, span.end).join("");
    p.append(node("button", { type: "button", className: "highlight", "aria-expanded": "false", onclick(event) {
      showGloss(event.currentTarget, word, () => request("/gloss?" + new URLSearchParams({
        reading: reading.id, span: span.id,
      })), false);
    } }, word));
    cursor = span.end;
  }
  p.append(wordsWithLookups(points, cursor, points.length, reading, paragraph));
  return p;
}

async function showGloss(anchor, word, lookup, canAdd) {
  if (anchor === marker) {
    closeGloss();
    return;
  }
  closeGloss();
  marker = anchor;
  marker.setAttribute("aria-expanded", "true");
  const result = node("div", { className: "panel-stack", role: "status", "aria-live": "polite" }, "Looking up the Russian meaning…");
  const popup = node("div", { className: "gloss-popover", role: "dialog", "aria-label": "Russian gloss for " + word },
    node("strong", {}, word),
    button("×", () => closeGloss(true), "text-button close", { "aria-label": "Close translation" }),
    result);
  popover = popup;
  document.body.append(popup);
  positionGloss(anchor, popup);

  try {
    const data = await lookup();
    if (popover !== popup) return;
    result.replaceChildren();
    if (data.russian) result.append(node("span", { lang: "ru" }, data.russian));
    else result.append(node("span", {}, "No Russian meaning is available for this word yet."));
    if (data.short_note) result.append(node("small", {}, data.short_note));
    if (data.origin && ["dictionary", "fallback"].includes(data.origin)) {
      result.append(node("small", {}, "Dictionary meaning"));
    }
    if (canAdd && data.lemma) {
      result.append(button("Add to my words", (event) => act(event.currentTarget, async () => {
        const saved = await post("/me/words", { lemma: data.lemma, meaning: data.russian || "", confirm_spelling: true });
        return () => {
          if (popover === popup && saved) result.append(feedback(data.lemma + " is in your personal list."));
          popup.querySelector("button.secondary")?.remove();
          positionGloss(anchor, popup);
        };
      }), "secondary"));
    }
  } catch (error) {
    if (popover === popup) result.replaceChildren(feedback(error.message, true));
  }
  if (popover === popup) positionGloss(anchor, popup);
}

function positionGloss(anchor, popup) {
  const rect = anchor.getBoundingClientRect();
  const x = Math.max(10, Math.min(rect.left, window.innerWidth - popup.offsetWidth - 10));
  const below = rect.bottom + 8;
  const y = below + popup.offsetHeight <= window.innerHeight - 10
    ? below : Math.max(10, rect.top - popup.offsetHeight - 8);
  popup.style.left = x + "px";
  popup.style.top = y + "px";
}

document.addEventListener("click", (event) => {
  if (popover && !popover.contains(event.target) && !marker?.contains(event.target)) closeGloss();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeGloss(true);
});
window.addEventListener("scroll", () => closeGloss(), { passive: true });
window.addEventListener("resize", () => closeGloss());

function showReading(plan, reading, current) {
  const number = reading.article_number ?? plan.in_cycle + 1;
  const attribution = node("p", { className: "attribution" }, reading.attribution, " ", originalLink(reading.source_url));
  const displayNotice = plan.notice && plan.notice !== plan.rotation?.reason && feedback(plan.notice);
  const spans = reading.spans ?? [];
  const body = node("div", { className: "reading-body" }, reading.paragraphs.map((text, index) =>
    readingParagraph(text, spans.filter((span) => span.paragraph === index), reading, index)));
  const meter = node("progress", { className: "article-progress", max: 100, value: 0, "aria-label": "Position in this article" });
  const submit = node("button", { type: "submit", className: "button primary" }, "Finish reading");
  const form = node("form", { className: "panel panel-stack", onsubmit(event) {
    event.preventDefault();
    const fields = new FormData(form);
    act(submit, async () => {
      const next = await post("/readings/" + path(reading.id) + "/finish", {
        plan_id: plan.id, rating: fields.get("rating") || "Good",
      });
      await showPlan(next, current);
    });
  } },
  node("fieldset", { className: "rating" }, node("legend", {}, "How did this reading feel?"),
    node("div", { className: "actions" }, ["Easy", "Good", "Hard"].map((rating) =>
      node("label", {}, node("input", { type: "radio", name: "rating", value: rating, checked: rating === "Good" }), rating)))),
  node("div", { className: "actions" }, submit));
  display(node("article", { className: "reader" },
    rotationMessage(plan.rotation),
    displayNotice,
    heading(reading.title, null, reading.topic + " · " + reading.cefr_level + " · Article " + number + " of " + plan.cycle_size),
    meter,
    reading.parts > 1 && node("p", {}, "Part ", reading.part, " of ", reading.parts),
    attribution,
    node("div", { className: "section panel panel-stack" },
      node("strong", {}, "Why this article"), node("p", {}, reading.reason),
      chips(reading.focus_words ?? plan.focus_words, new Set(spans.map((span) => span.lemma)))),
    body, form));
  atTop();
  const parts = [...body.children];
  if (!parts.length) return;
  const position = reading.position;
  const currentBookmark = { planId: plan.id, readingId: reading.id, parts, meter, restoring: true,
    saved: position ? `${position.paragraph}:${position.fraction}` : undefined };
  bookmark = currentBookmark;
  requestAnimationFrame(() => {
    if (bookmark !== currentBookmark) return;
    if (position && (position.paragraph > 0 || position.fraction > 0)) {
      const line = Math.min(165, Math.round(window.innerHeight * .27));
      const bounds = parts[position.paragraph]?.getBoundingClientRect();
      if (bounds) window.scrollTo(0, window.scrollY + bounds.top + bounds.height * position.fraction - line);
      meter.value = Math.round((position.paragraph + position.fraction) / parts.length * 100);
    }
    currentBookmark.restoring = false;
  });
}

function isAnswered(item) {
  return item.submitted !== undefined && item.submitted !== null && item.submitted !== false;
}

const draftAnswer = (item) => (item.draft || "").trim();

function showQuiz(plan, quiz, current) {
  const message = node("div", { hidden: true });
  const check = button("Check answers", (event) => act(event.currentTarget, async () => {
    const missing = quiz.items.find((item) => !isAnswered(item) && !draftAnswer(item));
    if (missing) {
      return () => {
        message.hidden = false;
        message.replaceChildren(feedback("Answer every question first.", true));
        document.getElementById("question-" + missing.id)?.scrollIntoView({ behavior: "smooth", block: "center" });
      };
    }
    for (const item of quiz.items.filter((entry) => !isAnswered(entry))) {
      const graded = await post("/quiz-items/" + path(item.id) + "/answer", { answer: draftAnswer(item) });
      item.submitted = typeof graded.submitted === "string" ? graded.submitted : draftAnswer(item);
      item.result = graded;
    }
    const next = await post("/quizzes/" + path(quiz.id) + "/complete");
    return () => showQuizResult(next, quiz, current);
  }), "primary");
  const leave = button("Leave for now", () => navigate("home"));
  const skip = button("Skip this check", (event) => act(event.currentTarget, async () => {
    const next = await post("/quizzes/" + path(quiz.id) + "/skip");
    return () => showQuizResult(next, quiz, current, { skipped: true });
  }), "text-button");
  display(node("section", { className: "reader" },
    heading("Vocabulary check", quiz.items.length + (quiz.items.length === 1 ? " question" : " questions")
      + ". Answer them all, then check your answers.", modes[mode] + " · Cycle " + plan.cycle),
    node("div", { className: "quiz-list" }, quiz.items.map(quizQuestion)),
    message,
    node("div", { className: "actions section" }, check, leave, skip),
    node("p", { className: "quiz-note" },
      "Leave for now keeps this check for later. Skipping closes it and keeps your words at their current stage.")));
  atTop();
  restoreScroll("quiz", quiz.id);
}

function quizQuestion(item) {
  const submitted = isAnswered(item);
  const kind = item.kind === "delayed" ? "Delayed recall" : capital(item.kind);
  const result = item.result || item;
  const instructions = item.context ? item.context : item.kind === "recognition"
    ? "Choose the Russian meaning." : "Type the meaning in Russian.";
  const remember = (event) => { item.draft = event.target.value; };
  const chosen = submitted ? item.submitted : draftAnswer(item);
  return node("div", { className: "panel panel-stack", id: "question-" + item.id },
    node("p", { className: "eyebrow" }, kind), node("h2", {}, item.context ? "Complete the prompt" : item.word),
    node("p", {}, instructions),
    Array.isArray(item.options) && item.options.length
      ? node("div", { className: "quiz-options" }, item.options.map((option) => {
        const text = typeof option === "string" ? option : option.label;
        const value = typeof option === "string" ? option : option.value ?? text;
        return node("label", { className: "option" },
          node("input", { type: "radio", name: "answer-" + item.id, value, disabled: submitted,
            checked: chosen === value, onchange: remember }),
          node("span", { lang: item.context ? "en" : "ru" }, text));
      }))
      : node("label", { className: "field" }, item.context ? "Your answer" : "Your answer in Russian",
        node("input", { name: "answer-" + item.id, autocomplete: "off", disabled: submitted,
          value: chosen || "", oninput: remember })),
    submitted && answerFeedback(item, result));
}

function answerFeedback(item, result) {
  return node("p", { className: "answer" + (result.correct ? "" : " wrong"), role: "status" },
    result.feedback || (result.correct ? "Correct." : "Keep practicing."),
    !result.correct && result.expected ? " The expected answer was “" + result.expected + "”." : "");
}

function quizReview(quiz) {
  const answered = (quiz?.items ?? []).filter(isAnswered);
  if (!answered.length) return null;
  return node("section", { className: "quiz-review", "aria-label": "Your answers" },
    node("h2", {}, "Your answers"),
    answered.map((item) => {
      const result = item.result || item;
      const lang = item.context ? "en" : "ru";
      const kind = item.kind === "delayed" ? "Delayed recall" : capital(item.kind);
      return node("div", { className: "review-row " + (result.correct ? "correct" : "wrong") },
        node("span", { className: "review-mark", "aria-label": result.correct ? "Correct" : "Incorrect" },
          result.correct ? "✓" : "✕"),
        node("div", { className: "review-word" }, node("strong", {}, item.word), node("small", {}, kind)),
        node("dl", { className: "review-answers" },
          node("div", {}, node("dt", {}, "Your answer"), node("dd", { lang, className: "given" }, item.submitted)),
          !result.correct && result.expected
            && node("div", {}, node("dt", {}, "Correct answer"), node("dd", { lang, className: "expected" }, result.expected))));
    }));
}

function showQuizResult(plan, quiz, current, { skipped = false } = {}) {
  scrollKey = undefined;
  const correct = quiz?.items.filter((item) => (item.result ?? item).correct).length;
  const focus = plan.focus_words ?? [];
  const proposed = plan.rotation?.added && focus.map((word) => word === plan.rotation.removed ? plan.rotation.added : word);
  display(node("section", { className: "reader" },
    skipped
      ? heading("Check skipped", "Your words keep their current stage. Choose what to study next.")
      : heading("Check complete", quiz ? correct + " of " + quiz.items.length + " correct." : "Choose what to study next."),
    quizReview(quiz),
    !skipped && rotationMessage(plan.rotation),
    chips(focus),
    node("div", { className: "actions section" },
      proposed && button("Confirm " + plan.rotation.added, (event) => act(event.currentTarget, async () => {
        const updated = await post("/plans/" + path(plan.id) + "/confirm-focus");
        await showTopics(current,updated.focus_words);
      }), "primary"),
      button("Continue in " + plan.topic, (event) => act(event.currentTarget, async () => {
        if (!focus.length) return pickFocus(current);
        try {
          await showPlan(await post("/plans", { mode, topic: plan.topic, focus_words: focus }),current);
        } catch (error) {
          if (error.status !== 409) throw error;
          await showTopics(current,focus);
        }
      })),
      button("Change category", (event) => act(event.currentTarget,
        () => focus.length ? showTopics(current,focus) : pickFocus(current))),
      button("Change focus words", (event) => act(event.currentTarget, () => pickFocus(current,focus,true))))));
  atTop();
}

function wordRows(words, teacher = false) {
  if (!words.length) return node("p", { className: "empty" }, "No words in this list yet.");
  return node("div", { className: "list" }, words.map((word) => {
    const details = [teacher ? "" : capital(word.source), word.exposures + " encounters"];
    if (word.reading_count != null && !teacher) details.push(word.reading_count + " available readings");
    if (teacher && word.failed_delayed_checks != null) details.push(word.failed_delayed_checks + " delayed checks missed");
    if (word.last_result !== undefined && word.last_result !== null) {
      const outcome = typeof word.last_result === "object" ? word.last_result.correct : word.last_result;
      details.push("Last check was " + (outcome === true || outcome === 1 ? "correct" : outcome === false || outcome === 0 ? "incorrect" : outcome));
    }
    return node("div", { className: "row" }, node("div", {},
      node("strong", {}, word.lemma),
      word.meaning && node("span", { lang: "ru", className: "word-meaning" }, " · ", word.meaning),
      node("small", {}, details.filter(Boolean).join(" · "))),
    node("span", { className: "chip " + word.status }, capital(word.status)));
  }));
}

async function vocabulary(current, filter = "", notice) {
  let words = await request("/me/words");
  if (current !== version) return;
  const feedbackBox = node("div", { hidden: true });
  const submit = node("button", { type: "submit", className: "button primary" }, "Add word");
  const lemmaInput = node("input", { name: "lemma", autocomplete: "off", placeholder: "e.g. maintain", required: true, maxlength: "40" });
  const meaningInput = node("input", { name: "meaning", placeholder: "Optional Russian meaning", maxlength: "100" });
  const form = node("form", { className: "form-row", onsubmit(event) {
    event.preventDefault();
    saveWord(submit, lemmaInput.value.trim());
  } },
  node("label", { className: "field" }, "English word", lemmaInput),
  node("label", { className: "field" }, "Russian meaning", meaningInput),
  submit);
  async function saveWord(control, lemma, confirmSpelling = false) {
    return act(control, async () => {
      const result = await post("/me/words", { lemma, meaning: meaningInput.value.trim(), confirm_spelling: confirmSpelling });
      if (result?.suggestion) {
        const suggestion = typeof result.suggestion === "string" ? result.suggestion : result.suggestion.lemma;
        return () => {
          feedbackBox.hidden = false;
          feedbackBox.replaceChildren(
            feedback("Did you mean “" + suggestion + "”?"),
            node("div", { className: "actions" },
              button("Use " + suggestion, (event) => saveWord(event.currentTarget, suggestion, true), "primary"),
              button("Keep " + lemma, (event) => saveWord(event.currentTarget, lemma, true))),
          );
        };
      }
      const updated = await request("/me/words");
      return () => {
        words = updated;
        filter = "";
        source.value = "";
        search.value = "";
        renderWords();
        form.reset();
        feedbackBox.hidden = false;
        feedbackBox.replaceChildren(feedback(result.lemma + " is in your personal list."), findWordButton(result));
      };
    });
  }
  lemmaInput.addEventListener("input", () => {
    feedbackBox.hidden = true;
  });
  const search = node("input", { type: "search", placeholder: "Search words…", "aria-label": "Search vocabulary", oninput: renderWords });
  const source = node("select", { "aria-label": "Filter vocabulary", onchange() { filter = source.value; renderWords(); } },
    [["", "All words"], ["teacher", "Homework"], ["personal", "Personal"]].map(([value, name]) =>
      node("option", { value, selected: filter === value }, name)));
  const wordList = node("div", { className: "vocabulary-board" });
  const expanded = new Set();
  const editor = panel(node("h2", {}, "Add a personal word"), notice && feedback(notice), form, feedbackBox);
  editor.hidden = !notice;
  const add = button("+ Add word", () => {
    editor.hidden = !editor.hidden;
    add.setAttribute("aria-expanded", String(!editor.hidden));
    if (!editor.hidden) lemmaInput.focus();
  }, "primary add-word", { "aria-expanded": String(!editor.hidden) });

  function renderWords() {
    const query = search.value.trim().toLowerCase();
    const visible = [...words].reverse().filter((word) => (!filter || filter === word.source)
      && (!query || `${word.lemma} ${word.meaning}`.toLowerCase().includes(query)));
    wordList.replaceChildren(...stages.map((stage) => {
      const group = visible.filter((word) => stage.group.includes(word.status));
      const limit = 5;
      const showAll = Boolean(query) || expanded.has(stage.name);
      return node("section", { className: "vocabulary-column " + stage.name.toLowerCase() },
        node("h2", {}, stageLabel(stage), node("strong", {}, group.length)),
        node("small", { className: "column-detail" }, stage.detail),
        group.length ? group.slice(0, showAll ? group.length : limit).map((word) => node("div", { className: "vocabulary-word" },
          node("div", { className: "word-title" }, node("span", {}, node("strong", {}, word.lemma),
            node("span", { className: "source-tag " + word.source }, word.source === "teacher" ? "Homework" : "Personal")), findWordButton(word)),
          node("div", { className: "word-subtitle" }, node("small", { lang: "ru" }, word.meaning),
            node("small", {}, word.exposures ? "Seen " + word.exposures + "×" : "New")))) : node("p", { className: "empty" }, "No words here yet."),
        !query && group.length > limit && button(showAll ? "Show fewer" : `Show ${group.length - limit} more`, () => {
          if (showAll) expanded.delete(stage.name);
          else expanded.add(stage.name);
          renderWords();
        }, "text-button", { "aria-label": showAll ? `Show fewer ${stage.name} words` : `Show ${group.length - limit} more ${stage.name} words` }));
    }));
  }

  renderWords();
  display(
    node("div", { className: "vocabulary-header" }, heading("My vocabulary", "Find an article for any word in your list."), add),
    editor,
    node("div", { className: "vocabulary-tools" }, search, source),
    wordList,
  );
}

function findWordButton(word) {
  return button("Find articles", () => {
    chooseMode(word.source === "teacher" ? "homework" : "personal");
    navigate("reading", { focus: [word.lemma] });
  }, "word-find", { "aria-label": "Find articles for " + word.lemma });
}

async function teacherClass(current) {
  const students = await request(classPath + "/students");
  if (current !== version) return;
  const assignMessage = node("div", { hidden: true });
  const input = node("input", { name: "words", placeholder: "maintain, significant, approach", maxlength: "300", required: true });
  const assign = node("button", { className: "button primary", type: "submit" }, "Assign words");
  const rows = node("div", { className: "list" }, students.map((student) => studentRow(student, current)));
  const assignment = node("form", { className: "form-row", onsubmit(event) {
    event.preventDefault();
    const words = input.value.trim();
    if (!words) return;
    act(assign, async () => {
      const result = await post(classPath + "/words", { words });
      const updated = await request(classPath + "/students");
      return () => {
        rows.replaceChildren(...updated.map((student) => studentRow(student, current)));
        assignMessage.hidden = false;
        const selected = Array.isArray(result.words) ? result.words.join(", ") : words;
        assignMessage.replaceChildren(feedback(result.added || result.assigned
          ? "Assignment saved for " + selected + "."
          : "These words were already assigned."));
        input.value = "";
      };
    });
  } }, node("label", { className: "field" }, "English words separated by commas", input), assign);

  display(heading("Class overview", "See how students remember the words you assigned.", user.classroom.name),
    node("section", { className: "class-code panel" }, node("div", {}, node("h2", {}, "Class code"),
      node("p", {}, "Share this code with students to unlock Homework.")),
      node("code", { className: "teacher-code" }, user.classroom.access_code)),
    panel(node("h2", {}, "Assign vocabulary"), assignment, assignMessage),
    node("section", { className: "section panel-stack" }, node("h2", {}, "Students"), panel(rows)));
}

function formatDay(raw) {
  const date = new Date(typeof raw === "number" && raw < 100000000000 ? raw * 1000 : raw);
  if (Number.isNaN(date.valueOf())) return String(raw);
  return new Intl.DateTimeFormat("en", { dateStyle: "medium", timeZone: "Asia/Tashkent" }).format(date);
}

function studentRow(student, current) {
  return node("div", { className: "row" },
    node("div", {}, node("strong", {}, student.name), node("small", {}, student.level),
      node("div", { className: "actions student-stages" }, ["learning", "recognized", "recalled", "mastered"].map((stage) =>
        node("span", { className: "chip " + stage }, capital(stage), " ", student.stages?.[stage] ?? 0)))),
    button("View progress", (event) => act(event.currentTarget, () => studentDetail(student.id, current)), "secondary", {
      "aria-label": "View progress for " + student.name,
    }));
}

async function studentDetail(studentId, current) {
  const data = await request(classPath + "/students/" + path(studentId));
  if (current !== version) return;
  const activity = Array.isArray(data.recent_activity) ? data.recent_activity : [];
  display(button("← Back to class", () => navigate("class"), "text-button"),
    heading(data.student.name, "Retention and recent activity for teacher-assigned work.", data.student.level),
    panel(node("h2", {}, "Assigned words"), wordRows(data.words, true)),
    node("section", { className: "section" }, panel(node("h2", {}, "Recent homework readings"),
      activity.length ? node("div", { className: "list" }, activity.map((entry) =>
        node("div", { className: "row" }, node("strong", {}, entry.title || entry.topic),
          node("small", {}, [entry.topic, entry.finished_at && formatDay(entry.finished_at)].filter(Boolean).join(" · ")))))
        : node("p", {}, "No homework readings yet."))));
  atTop();
}

async function leaderboard(current, period = "weekly") {
  if (!classPath) { display(heading("Class leaderboard", "Join a class from Homework to see its ranking.")); return; }
  const data = await request(classPath + "/leaderboard?period=" + path(period));
  if (current !== version) return;
  const teacher = user.role === "teacher";
  display(heading("Class leaderboard", "Points reflect reading and vocabulary retention."),
    node("div", { className: "actions" }, [["weekly", "This week"], ["all", "All time"]].map(([value, label]) =>
      button(label, (event) => act(event.currentTarget, () => leaderboard(current, value)), "secondary", {
        "aria-pressed": value === period,
      }))),
    teacher && node("section", { className: "section" }, panel(
      node("p", {}, data.visible ? "Students can see this ranking." : "This ranking is hidden from students."),
      node("div", { className: "actions" }, button(data.visible ? "Hide from students" : "Show to students",
        (event) => act(event.currentTarget, async () => {
          await request(classPath + "/leaderboard", { method: "PATCH", body: { visible: !data.visible } });
          await leaderboard(current, period);
        }))))),
    node("section", { className: "section" }, panel(data.visible || teacher
      ? data.entries.length
        ? node("div", { className: "list" }, data.entries.map((entry, index) => node("div", { className: "row" },
          node("span", {}, index + 1, ". ", node("strong", {}, entry.name)), node("span", { className: "chip" }, entry.points, " points"))))
        : node("p", {}, "No point events yet.")
      : node("p", {}, "The class leaderboard is hidden."))));
}

async function navigate(page, { wordNotice, resumeMode, focus, notice, draft, replace } = {}) {
  const current = ++version;
  await saveScroll();
  if (current !== version) return;
  scrollKey = undefined;
  clearTimeout(bookmark?.timer);
  bookmark = undefined;
  view = page;
  const target = entryPaths[page] ?? "/";
  if (window.location.pathname !== target) history[replace ? "replaceState" : "pushState"](null, "", target);
  closeGloss();
  toast.hidden = true;
  shell(page);
  window.scrollTo(0, 0);
  content.replaceChildren(node("p", { className: "loading", role: "status" }, "Loading Wordwell…"));
  const screens = { landing, login: () => accountForm(current, false, notice), register: () => accountForm(current, true, notice, draft),
    role: () => chooseRole(current, draft), home: overview, reading: () => learn(current, { resumeMode, focus }),
    words: () => vocabulary(current, "", wordNotice), class: teacherClass, progress: progressPage, ranking: leaderboard };
  if (user) preference("wordwell.view." + user.id, page);
  try {
    await screens[view](current);
  } catch (error) {
    if (current !== version) return;
    if (error.status === 401 && user) return endSession(endedMessage);
    notify(error);
    display(heading("Wordwell couldn’t load this page"), feedback(error.message, true),
      button("Try again", () => navigate(page), "primary"));
  }
}

function entryPage() {
  return window.location.pathname === "/login" ? "login" : window.location.pathname === "/register" ? "register" : "landing";
}

window.addEventListener("popstate", () => {
  if (user) {
    if (window.location.pathname !== "/") history.replaceState(null, "", "/");
  } else {
    navigate(entryPage(), { replace: true });
  }
});

async function start() {
  shell("login");
  content.replaceChildren(node("p", { className: "loading", role: "status" }, "Opening Wordwell…"));
  if (preference(pendingLogout)) {
    try {
      await request("/auth/logout", { method: "POST", signal: AbortSignal.timeout(5000) });
      preference(pendingLogout, null);
    } catch {
      return endSession("You’ve left this workspace. Wordwell will finish signing you out when it can reconnect.");
    }
    return endSession();
  }
  try {
    await enterAccount(await request("/auth/me"));
  } catch (error) {
    await navigate(entryPage(), { notice: error.status === 401 ? "" : error.message, replace: true });
  }
}

start();
