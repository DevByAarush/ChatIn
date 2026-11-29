(() => {
    "use strict";

    async function api(path, options = {}) {
        if (window.location.protocol === "file:") {
            throw new Error(
                "Please run 'python app.py' and open http://localhost:3000 instead of opening the HTML file directly."
            );
        }

        let res;
        try {
            res = await fetch(path, {
                credentials: "same-origin",
                headers: {
                    "Content-Type": "application/json",
                    ...(options.headers || {}),
                },
                ...options,
            });
        } catch {
            throw new Error(
                "Cannot reach the Flask backend. Make sure 'python app.py' is running at http://localhost:3000."
            );
        }

        let data = {};
        try {
            data = await res.json();
        } catch {
            data = {};
        }

        if (!res.ok) {
            const err = new Error(data.error || `Request failed (${res.status})`);
            err.status = res.status;
            err.data = data;
            throw err;
        }
        return data;
    }

    function setStatus(el, text, type = "info") {
        if (!el) return;
        el.textContent = text || "";
        el.className = "status-msg";
        if (!text) {
            el.classList.add("hidden");
            return;
        }
        el.classList.add(type);
    }

    function escapeHtml(text) {
        return text
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    function renderFormattedText(raw) {
        const parts = String(raw || "").split(/(```[\s\S]*?```)/g);
        return parts
            .map((part) => {
                if (part.startsWith("```") && part.endsWith("```")) {
                    const inner = part.slice(3, -3).replace(/^[a-zA-Z0-9_-]+\n/, "");
                    return `<pre><code>${escapeHtml(inner.trimEnd())}</code></pre>`;
                }
                let safe = escapeHtml(part);
                safe = safe.replace(/`([^`\n]+)`/g, "<code>$1</code>");
                safe = safe.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
                return safe.replace(/\n/g, "<br>");
            })
            .join("");
    }

    function startCooldown(button, seconds = 30) {
        if (!button) return;
        const originalText = button.dataset.label || button.textContent;
        button.dataset.label = originalText;
        let remaining = seconds;
        button.disabled = true;
        button.textContent = `Resend (${remaining}s)`;

        const timer = setInterval(() => {
            remaining -= 1;
            if (remaining <= 0) {
                clearInterval(timer);
                button.disabled = false;
                button.textContent = originalText;
            } else {
                button.textContent = `Resend (${remaining}s)`;
            }
        }, 1000);
    }

    async function initHome() {
        const navAuth = document.querySelector("[data-nav-auth]");
        if (!navAuth) return;
        try {
            const me = await api("/api/auth/me", { method: "GET" });
            if (me.authenticated) {
                navAuth.innerHTML = "";
                const chatLink = document.createElement("a");
                chatLink.href = "chats.html";
                chatLink.textContent = "Open Chat";

                const logoutLink = document.createElement("a");
                logoutLink.href = "#";
                logoutLink.textContent = "Logout";
                logoutLink.addEventListener("click", async (e) => {
                    e.preventDefault();
                    await api("/api/auth/logout", { method: "POST" });
                    window.location.reload();
                });

                navAuth.append(chatLink, logoutLink);
            }
        } catch {
            // Keep default Login / Register links if offline or unauthenticated.
        }
    }

    async function initLogin() {
        const form = document.getElementById("login-form");
        const statusEl = document.getElementById("status-msg");
        if (!form) return;

        const params = new URLSearchParams(window.location.search);
        if (params.get("reset") === "1") {
            setStatus(statusEl, "Password updated. You can now log in.", "success");
        } else {
            setStatus(statusEl, "");
        }

        try {
            const me = await api("/api/auth/me", { method: "GET" });
            if (me.authenticated) {
                window.location.href = params.get("next") || "chats.html";
                return;
            }
        } catch {
            // Not logged in.
        }

        form.addEventListener("submit", async (e) => {
            e.preventDefault();
            const submitBtn = form.querySelector('button[type="submit"]');
            submitBtn.disabled = true;
            setStatus(statusEl, "Signing in...", "info");

            const email = form.email.value.trim();
            const password = form.password.value;

            try {
                await api("/api/auth/login", {
                    method: "POST",
                    body: JSON.stringify({ email, password }),
                });
                window.location.href = params.get("next") || "chats.html";
            } catch (err) {
                if (err.data && err.data.needs_verification) {
                    setStatus(statusEl, `${err.message} Redirecting to verification...`, "error");
                    setTimeout(() => {
                        window.location.href = `register.html?verify=${encodeURIComponent(email)}`;
                    }, 1200);
                } else {
                    setStatus(statusEl, err.message, "error");
                }
            } finally {
                submitBtn.disabled = false;
            }
        });
    }

    function initRegister() {
        const regForm = document.getElementById("register-form");
        const otpForm = document.getElementById("otp-form");
        const resendBtn = document.getElementById("resend-otp-btn");
        const emailLabel = document.getElementById("otp-email-label");
        const statusEl = document.getElementById("status-msg");
        if (!regForm || !otpForm) return;

        setStatus(statusEl, "");
        let pendingEmail = "";

        const params = new URLSearchParams(window.location.search);
        const verifyEmail = params.get("verify");
        if (verifyEmail) {
            pendingEmail = verifyEmail.trim();
            regForm.email.value = pendingEmail;
            emailLabel.textContent = pendingEmail;
            otpForm.classList.remove("hidden");
            setStatus(statusEl, "Enter your 6-digit OTP or click Resend OTP.", "info");
        }

        regForm.addEventListener("submit", async (e) => {
            e.preventDefault();
            const submitBtn = regForm.querySelector('button[type="submit"]');
            submitBtn.disabled = true;
            setStatus(statusEl, "Creating account and sending OTP...", "info");

            const email = regForm.email.value.trim();
            const password = regForm.password.value;
            const confirm_password = regForm.confirm_password.value;

            try {
                const res = await api("/api/auth/register", {
                    method: "POST",
                    body: JSON.stringify({ email, password, confirm_password }),
                });
                pendingEmail = res.email;
                emailLabel.textContent = pendingEmail;
                otpForm.classList.remove("hidden");
                const note = res.dev_otp ? ` (Dev OTP: ${res.dev_otp})` : "";
                setStatus(statusEl, `${res.message}${note}`, "success");
                startCooldown(resendBtn, 30);
            } catch (err) {
                setStatus(statusEl, err.message, "error");
            } finally {
                submitBtn.disabled = false;
            }
        });

        otpForm.addEventListener("submit", async (e) => {
            e.preventDefault();
            if (!pendingEmail) {
                setStatus(statusEl, "Please submit your email and password first.", "error");
                return;
            }
            const submitBtn = otpForm.querySelector('button[type="submit"]');
            submitBtn.disabled = true;
            setStatus(statusEl, "Verifying code...", "info");

            try {
                await api("/api/auth/verify-otp", {
                    method: "POST",
                    body: JSON.stringify({
                        email: pendingEmail,
                        otp: otpForm.otp.value.trim(),
                    }),
                });
                setStatus(statusEl, "Verified! Redirecting...", "success");
                window.location.href = "chats.html";
            } catch (err) {
                setStatus(statusEl, err.message, "error");
            } finally {
                submitBtn.disabled = false;
            }
        });

        resendBtn.addEventListener("click", async () => {
            const email = pendingEmail || regForm.email.value.trim();
            if (!email) {
                setStatus(statusEl, "Enter your email address first.", "error");
                return;
            }
            setStatus(statusEl, "Sending a new OTP...", "info");
            try {
                const res = await api("/api/auth/resend-otp", {
                    method: "POST",
                    body: JSON.stringify({ email, purpose: "register" }),
                });
                const note = res.dev_otp ? ` (Dev OTP: ${res.dev_otp})` : "";
                setStatus(statusEl, `${res.message}${note}`, "success");
                startCooldown(resendBtn, 30);
            } catch (err) {
                setStatus(statusEl, err.message, "error");
            }
        });
    }

    function initForgot() {
        const sendForm = document.getElementById("forgot-send-form");
        const resetForm = document.getElementById("forgot-reset-form");
        const resendBtn = document.getElementById("resend-reset-btn");
        const emailLabel = document.getElementById("reset-email-label");
        const statusEl = document.getElementById("status-msg");
        if (!sendForm || !resetForm) return;

        setStatus(statusEl, "");
        let resetEmail = "";

        sendForm.addEventListener("submit", async (e) => {
            e.preventDefault();
            const submitBtn = sendForm.querySelector('button[type="submit"]');
            submitBtn.disabled = true;
            resetEmail = sendForm.email.value.trim();
            setStatus(statusEl, "Sending reset code...", "info");

            try {
                const res = await api("/api/auth/forgot-password", {
                    method: "POST",
                    body: JSON.stringify({ email: resetEmail }),
                });
                emailLabel.textContent = resetEmail;
                resetForm.classList.remove("hidden");
                const note = res.dev_otp ? ` (Dev OTP: ${res.dev_otp})` : "";
                setStatus(statusEl, `${res.message}${note}`, "success");
                startCooldown(resendBtn, 30);
            } catch (err) {
                setStatus(statusEl, err.message, "error");
            } finally {
                submitBtn.disabled = false;
            }
        });

        resetForm.addEventListener("submit", async (e) => {
            e.preventDefault();
            const submitBtn = resetForm.querySelector('button[type="submit"]');
            submitBtn.disabled = true;
            setStatus(statusEl, "Updating password...", "info");

            try {
                await api("/api/auth/reset-password", {
                    method: "POST",
                    body: JSON.stringify({
                        email: resetEmail || sendForm.email.value.trim(),
                        otp: resetForm.otp.value.trim(),
                        new_password: resetForm.new_password.value,
                        confirm_password: resetForm.confirm_password.value,
                    }),
                });
                window.location.href = "login.html?reset=1";
            } catch (err) {
                setStatus(statusEl, err.message, "error");
            } finally {
                submitBtn.disabled = false;
            }
        });

        resendBtn.addEventListener("click", async () => {
            const email = resetEmail || sendForm.email.value.trim();
            if (!email) {
                setStatus(statusEl, "Enter your email address first.", "error");
                return;
            }
            setStatus(statusEl, "Resending reset code...", "info");
            try {
                const res = await api("/api/auth/resend-otp", {
                    method: "POST",
                    body: JSON.stringify({ email, purpose: "reset" }),
                });
                const note = res.dev_otp ? ` (Dev OTP: ${res.dev_otp})` : "";
                setStatus(statusEl, `${res.message}${note}`, "success");
                startCooldown(resendBtn, 30);
            } catch (err) {
                setStatus(statusEl, err.message, "error");
            }
        });
    }

    async function initChats() {
        const emailBadge = document.getElementById("chats-user-email");
        const logoutBtn = document.getElementById("chats-logout-btn");
        try {
            const me = await api("/api/auth/me", { method: "GET" });
            if (!me.authenticated) {
                window.location.href = "login.html?next=chats.html";
                return;
            }
            if (emailBadge) {
                emailBadge.textContent = `Signed in as ${me.user.email}`;
            }
        } catch {
            window.location.href = "login.html?next=chats.html";
            return;
        }

        if (logoutBtn) {
            logoutBtn.addEventListener("click", async () => {
                await api("/api/auth/logout", { method: "POST" });
                window.location.href = "login.html";
            });
        }
    }

    async function initChat() {
        const sidebar = document.getElementById("chat-sidebar");
        const backdrop = document.getElementById("sidebar-backdrop");
        const menuToggleBtn = document.getElementById("menu-toggle-btn");
        const newChatBtn = document.getElementById("new-chat-btn");
        const convListEl = document.getElementById("conversation-list");
        const userBadge = document.getElementById("user-email-badge");
        const logoutBtn = document.getElementById("logout-btn");
        const chatTitleEl = document.getElementById("chat-title");
        const modelBadgeEl = document.getElementById("active-model-badge");
        const messagesEl = document.getElementById("chat-messages");
        const emptyStateEl = document.getElementById("chat-empty-state");
        const errorEl = document.getElementById("chat-error");
        const chatForm = document.getElementById("chat-form");
        const chatInput = document.getElementById("chat-input");
        const sendBtn = document.getElementById("send-btn");

        if (!chatForm) return;

        let activeConversationId = null;
        let isSending = false;

        try {
            const me = await api("/api/auth/me", { method: "GET" });
            if (!me.authenticated) {
                window.location.href = "login.html?next=chat.html";
                return;
            }
            userBadge.textContent = me.user.email;
        } catch {
            window.location.href = "login.html?next=chat.html";
            return;
        }

        function setSidebarOpen(open) {
            sidebar.classList.toggle("open", open);
            backdrop.classList.toggle("open", open);
        }

        menuToggleBtn.addEventListener("click", () => {
            setSidebarOpen(!sidebar.classList.contains("open"));
        });
        backdrop.addEventListener("click", () => setSidebarOpen(false));

        async function loadModelInfo() {
            try {
                const data = await api("/api/model", { method: "GET" });
                if (data.model && data.model.label) {
                    modelBadgeEl.textContent = data.model.label;
                }
            } catch {
                // Keep static fallback badge.
            }
        }

        function appendMessageBubble(role, content, modelId = null) {
            emptyStateEl.classList.add("hidden");

            const row = document.createElement("div");
            row.className = `msg-row ${role}`;

            const bubble = document.createElement("div");
            bubble.className = `msg-bubble ${role}`;

            const body = document.createElement("div");
            body.className = "msg-content";
            body.innerHTML = renderFormattedText(content);
            bubble.appendChild(body);

            if (role === "assistant") {
                const meta = document.createElement("div");
                meta.className = "msg-meta";

                const modelTag = document.createElement("span");
                modelTag.textContent = "ChatIn";

                const copyBtn = document.createElement("button");
                copyBtn.type = "button";
                copyBtn.className = "copy-btn";
                copyBtn.textContent = "Copy";
                copyBtn.addEventListener("click", async () => {
                    try {
                        await navigator.clipboard.writeText(content);
                        copyBtn.textContent = "Copied";
                        setTimeout(() => {
                            copyBtn.textContent = "Copy";
                        }, 1500);
                    } catch {
                        copyBtn.textContent = "Failed";
                    }
                });

                meta.append(modelTag, copyBtn);
                bubble.appendChild(meta);
            }

            row.appendChild(bubble);
            messagesEl.appendChild(row);
            messagesEl.scrollTop = messagesEl.scrollHeight;
            return row;
        }

        function showTypingIndicator() {
            emptyStateEl.classList.add("hidden");
            const row = document.createElement("div");
            row.className = "msg-row assistant";
            row.id = "typing-indicator";
            row.innerHTML = `<div class="msg-bubble assistant typing"><span></span><span></span><span></span></div>`;
            messagesEl.appendChild(row);
            messagesEl.scrollTop = messagesEl.scrollHeight;
        }

        function removeTypingIndicator() {
            document.getElementById("typing-indicator")?.remove();
        }

        function resetToNewChat() {
            activeConversationId = null;
            chatTitleEl.textContent = "New Chat";
            setStatus(errorEl, "");
            messagesEl.querySelectorAll(".msg-row").forEach((node) => node.remove());
            emptyStateEl.classList.remove("hidden");
            renderConversationsList();
            setSidebarOpen(false);
            chatInput.focus();
        }

        let conversationsCache = [];

        function renderConversationsList() {
            convListEl.innerHTML = "";
            if (!conversationsCache.length) {
                const emptyLi = document.createElement("li");
                emptyLi.className = "conversation-empty";
                emptyLi.textContent = "No saved chats yet";
                convListEl.appendChild(emptyLi);
                return;
            }

            conversationsCache.forEach((conv) => {
                const li = document.createElement("li");
                li.className = `conversation-item${conv.id === activeConversationId ? " active" : ""}`;

                const openBtn = document.createElement("button");
                openBtn.type = "button";
                openBtn.className = "conversation-open";
                openBtn.textContent = conv.title;
                openBtn.title = conv.title;
                openBtn.addEventListener("click", () => openConversation(conv.id));

                const delBtn = document.createElement("button");
                delBtn.type = "button";
                delBtn.className = "conversation-del";
                delBtn.setAttribute("aria-label", `Delete ${conv.title}`);
                delBtn.textContent = "×";
                delBtn.addEventListener("click", async (e) => {
                    e.stopPropagation();
                    await deleteConversation(conv.id);
                });

                li.append(openBtn, delBtn);
                convListEl.appendChild(li);
            });
        }

        async function loadConversations() {
            try {
                const data = await api("/api/conversations", { method: "GET" });
                conversationsCache = data.conversations || [];
                renderConversationsList();
            } catch {
                // Ignore transient list errors.
            }
        }

        async function openConversation(convId) {
            setStatus(errorEl, "");
            try {
                const data = await api(`/api/conversations/${convId}`, { method: "GET" });
                activeConversationId = data.conversation.id;
                chatTitleEl.textContent = data.conversation.title;

                messagesEl.querySelectorAll(".msg-row").forEach((node) => node.remove());
                if ((data.messages || []).length === 0) {
                    emptyStateEl.classList.remove("hidden");
                } else {
                    data.messages.forEach((m) =>
                        appendMessageBubble(m.role, m.content, m.model_id)
                    );
                }
                renderConversationsList();
                setSidebarOpen(false);
            } catch (err) {
                setStatus(errorEl, err.message, "error");
            }
        }

        async function deleteConversation(convId) {
            try {
                await api(`/api/conversations/${convId}`, { method: "DELETE" });
                conversationsCache = conversationsCache.filter((c) => c.id !== convId);
                if (activeConversationId === convId) {
                    resetToNewChat();
                } else {
                    renderConversationsList();
                }
            } catch (err) {
                setStatus(errorEl, err.message, "error");
            }
        }

        async function sendMessage(text) {
            const message = text.trim();
            if (!message || isSending) return;

            isSending = true;
            sendBtn.disabled = true;
            setStatus(errorEl, "");
            appendMessageBubble("user", message);
            chatInput.value = "";
            chatInput.style.height = "auto";
            showTypingIndicator();

            try {
                const res = await api("/api/chat", {
                    method: "POST",
                    body: JSON.stringify({
                        conversation_id: activeConversationId,
                        message,
                    }),
                });
                removeTypingIndicator();
                activeConversationId = res.conversation_id;
                chatTitleEl.textContent = res.title;
                appendMessageBubble("assistant", res.reply, res.model_id);
                await loadConversations();
            } catch (err) {
                removeTypingIndicator();
                if (err.data && err.data.conversation_id && !activeConversationId) {
                    activeConversationId = err.data.conversation_id;
                    await loadConversations();
                }
                setStatus(errorEl, err.message, "error");
            } finally {
                isSending = false;
                sendBtn.disabled = false;
                chatInput.focus();
            }
        }

        newChatBtn.addEventListener("click", resetToNewChat);

        logoutBtn.addEventListener("click", async () => {
            await api("/api/auth/logout", { method: "POST" });
            window.location.href = "login.html";
        });

        document.querySelectorAll(".prompt-chip").forEach((chip) => {
            chip.addEventListener("click", () => {
                sendMessage(chip.dataset.prompt || chip.textContent);
            });
        });

        chatInput.addEventListener("input", () => {
            chatInput.style.height = "auto";
            chatInput.style.height = `${Math.min(chatInput.scrollHeight, 160)}px`;
        });

        chatInput.addEventListener("keydown", (e) => {
            if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                chatForm.requestSubmit();
            }
        });

        chatForm.addEventListener("submit", (e) => {
            e.preventDefault();
            sendMessage(chatInput.value);
        });

        await Promise.all([loadModelInfo(), loadConversations()]);
    }

    document.addEventListener("DOMContentLoaded", () => {
        const page = document.body.dataset.page;
        if (page === "home") initHome();
        else if (page === "login") initLogin();
        else if (page === "register") initRegister();
        else if (page === "forgot") initForgot();
        else if (page === "chats") initChats();
        else if (page === "chat") initChat();
    });
})();
