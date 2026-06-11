#!/usr/bin/env python3
import http.server
import json
import subprocess
import time
import os
import sys
import hashlib
import re

PORT = 8089
AGENTAPI_PATH = "/Users/martinramos/.gemini/antigravity/bin/agentapi"
BRAIN_DIR = "/Users/martinramos/.gemini/antigravity/brain"
CACHE_FILE = os.path.expanduser("~/.hermes/bridge/antigravity_bridge_cache.json")

def get_antigravity_env():
    # Attempt to auto-detect port and token from the running language_server process
    csrf_token = None
    ls_address = None
    
    try:
        # 1. Detect CSRF Token from ps args
        result = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True, check=True)
        for line in result.stdout.splitlines():
            if "language_server" in line and "--csrf_token" in line:
                match = re.search(r"--csrf_token\s+([a-f0-9\-]+)", line)
                if match:
                    csrf_token = match.group(1)
                    break
        
        # 2. Detect Port from lsof listening on language_server
        result = subprocess.run(["lsof", "-i", "-P", "-n"], capture_output=True, text=True, check=True)
        ports = []
        for line in result.stdout.splitlines():
            if "language_" in line and "LISTEN" in line:
                match = re.search(r"TCP\s+(?:127\.0\.0\.1|localhost|\*):(\d+)\s+\(LISTEN\)", line)
                if match:
                    ports.append(match.group(1))
        
        # Eliminate duplicates
        ports = list(dict.fromkeys(ports))
        
        # Probe ports to find the working gRPC one
        if csrf_token and ports:
            for port in ports:
                test_env = os.environ.copy()
                test_env["ANTIGRAVITY_CSRF_TOKEN"] = csrf_token
                test_env["ANTIGRAVITY_LS_ADDRESS"] = f"localhost:{port}"
                try:
                    # Run a light metadata check command with a dummy ID to see if we get a response
                    res = subprocess.run([AGENTAPI_PATH, "get-conversation-metadata", "dummy-id"], 
                                         capture_output=True, text=True, env=test_env, timeout=2.0)
                    # A working gRPC port will respond with "trajectory not found: dummy-id" (or similar error message),
                    # rather than connection error / EOF.
                    # Good response: {"response": {}, "error": "rpc error: code = Unknown desc = trajectory not found: dummy-id"}
                    # Bad port response: {"response": {}, "error": "rpc error: code = Unavailable desc = connection error: ..."}
                    if "trajectory not found" in res.stdout or "trajectory not found" in res.stderr:
                        ls_address = f"localhost:{port}"
                        sys.stderr.write(f"Probed and found working gRPC port: {port}\n")
                        sys.stderr.flush()
                        break
                    # Also checking if we get some other authentication/valid error that indicates gRPC is talking:
                    elif "invalid CSRF token" in res.stdout or "invalid CSRF token" in res.stderr:
                        ls_address = f"localhost:{port}"
                        sys.stderr.write(f"Probed port {port}: returned invalid CSRF token error (gRPC is active)\n")
                        sys.stderr.flush()
                        break
                except Exception as e:
                    sys.stderr.write(f"Error probing port {port}: {str(e)}\n")
                    sys.stderr.flush()
            
            # If probing failed to identify a working port, default to the last one
            if not ls_address:
                ls_address = f"localhost:{ports[-1]}"
                sys.stderr.write(f"Probing did not find a clear working gRPC port. Defaulting to {ports[-1]}\n")
                sys.stderr.flush()
        elif ports:
            ls_address = f"localhost:{ports[-1]}"
            
    except Exception as e:
        sys.stderr.write(f"Error auto-detecting environment: {str(e)}\n")
        sys.stderr.flush()

    env = os.environ.copy()
    env["ANTIGRAVITY_PROJECT_ID"] = "903072e6-e15c-414c-bf88-68744b284e02"
    if csrf_token:
        env["ANTIGRAVITY_CSRF_TOKEN"] = csrf_token
    else:
        # Fallback to last known token if auto-detection failed
        env["ANTIGRAVITY_CSRF_TOKEN"] = "58743a6c-621e-4826-8959-f426e16c5d59"
        
    if ls_address:
        env["ANTIGRAVITY_LS_ADDRESS"] = ls_address
    else:
        # Fallback to last known port
        env["ANTIGRAVITY_LS_ADDRESS"] = "localhost:52004"
        
    return env, csrf_token, ls_address

def load_cache():
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {}

def save_cache(cache):
    try:
        with open(CACHE_FILE, "w") as f:
            json.dump(cache, f)
    except Exception:
        pass

def get_messages_hash(messages):
    standardized = []
    for msg in messages:
        standardized.append({
            "role": msg.get("role", ""),
            "content": msg.get("content", "")
        })
    serial = json.dumps(standardized, sort_keys=True)
    return hashlib.sha256(serial.encode("utf-8")).hexdigest()

def trim_messages(messages, max_history=10):
    if len(messages) <= max_history:
        return messages
    system_msg = None
    if messages[0].get("role") == "system":
        system_msg = messages[0]
        chat_msgs = messages[1:]
    else:
        chat_msgs = messages
    
    trimmed = chat_msgs[-max_history:]
    if system_msg:
        return [system_msg] + trimmed
    return trimmed

def format_messages(messages):
    prompt_parts = []
    
    # Inject high-priority instructions to disable native tools and bypass agent loops
    prompt_parts.append(
        "System: IMPORTANT SANDBOX BOUNDARY RULES:\n"
        "You are acting as a stateless language model backend for Hermes. "
        "You DO NOT have access to any native tools (such as list_directory, view_file, run_command, etc.). "
        "All native tools are disabled. Do not attempt to use them or generate native tool calls. "
        "If you want to run a tool, you must output the tool call as raw text in the specific format (e.g. XML tags or JSON blocks) requested by the user prompt, so the outer Hermes environment can execute it."
    )
    
    for msg in messages:
        role = msg.get("role", "")
        content = msg.get("content", "")
        if role == "system":
            prompt_parts.append(f"System: {content}")
        elif role == "user":
            prompt_parts.append(f"User: {content}")
        elif role == "assistant":
            prompt_parts.append(f"Assistant: {content}")
            
    return "\n\n".join(prompt_parts)

def generate_local_title(messages):
    # Default fallback
    fallback_title = "Antigravity Chat"
    
    # Try to find the user's first query from the title prompt content
    for msg in messages:
        content = msg.get("content", "")
        # Find the section after "User: User:" or "User:" in the title prompt
        lines = content.splitlines()
        for line in lines:
            line = line.strip()
            if line.startswith("User:") or line.startswith("User: User:"):
                # Clean prefix
                cleaned = re.sub(r"^User:\s*(User:\s*)?", "", line).strip()
                if cleaned:
                    # Take first 5 words
                    words = cleaned.split()
                    if words:
                        title_words = words[:5]
                        title = " ".join(title_words)
                        # Remove trailing punctuation
                        title = re.sub(r"[^\w\s-]", "", title)
                        return title.title()
    return fallback_title

class AntigravityBridgeHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        sys.stderr.write(f"[{self.log_date_time_string()}] " + (format % args) + "\n")
        sys.stderr.flush()

    def do_GET(self):
        if self.path == "/v1/models":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            models = {
                "object": "list",
                "data": [
                    {"id": "antigravity-pro", "object": "model", "owned_by": "google"},
                    {"id": "antigravity-flash", "object": "model", "owned_by": "google"}
                ]
            }
            self.wfile.write(json.dumps(models).encode("utf-8"))
            return
        
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        if self.path in ["/v1/chat/completions", "/chat/completions"]:
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length)
            
            try:
                req_body = json.loads(post_data.decode("utf-8"))
            except Exception as e:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(json.dumps({"error": f"Invalid JSON: {str(e)}"}).encode("utf-8"))
                return

            messages = req_body.get("messages", [])
            if not messages:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(json.dumps({"error": "No messages provided"}).encode("utf-8"))
                return
            
            stream_requested = req_body.get("stream", False)
            req_model = req_body.get("model", "antigravity-pro")
            
            model_arg = "--model=pro"
            if "flash" in req_model.lower() or "lite" in req_model.lower():
                model_arg = "--model=flash"

            # Helper: send a text message back to Hermes in the correct format
            def send_text_response(text, msg_id="chatcmpl-msg"):
                """Send text back as SSE stream or JSON depending on what Hermes requested."""
                if stream_requested:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    created_time = int(time.time())
                    chunk_size = 40
                    chunks = [text[i:i+chunk_size] for i in range(0, len(text), chunk_size)]
                    for chunk in chunks:
                        chunk_data = {
                            "id": msg_id,
                            "object": "chat.completion.chunk",
                            "created": created_time,
                            "model": req_model,
                            "choices": [{"index": 0, "delta": {"role": "assistant", "content": chunk}, "finish_reason": None}]
                        }
                        self.wfile.write(f"data: {json.dumps(chunk_data)}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    # Final stop chunk
                    final = {
                        "id": msg_id,
                        "object": "chat.completion.chunk",
                        "created": created_time,
                        "model": req_model,
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]
                    }
                    self.wfile.write(f"data: {json.dumps(final)}\n\n".encode("utf-8"))
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "id": msg_id,
                        "object": "chat.completion",
                        "created": int(time.time()),
                        "model": req_model,
                        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
                    }).encode("utf-8"))

            # Intercept and locally handle utility/stateless requests (e.g. title generation)
            is_utility = False
            for msg in messages:
                content = msg.get("content", "")
                if "Generate a short, descriptive title" in content or "Generate a title" in content:
                    is_utility = True
                    break

            if is_utility:
                local_title = generate_local_title(messages)
                self.log_message("Intercepted title request. Generated local title: %s", local_title)
                send_text_response(local_title, msg_id="chatcmpl-title")
                return

            # Auto-detect tokens and port dynamically from active processes
            env, csrf_token, ls_address = get_antigravity_env()
            self.log_message("Auto-detected Antigravity settings - token: %s, port: %s", csrf_token, ls_address)

            # Check cache for existing conversation
            cache = load_cache()
            conv_id = None
            is_new = True
            
            if len(messages) > 1:
                h_prefix = get_messages_hash(messages[:-1])
                conv_id = cache.get(h_prefix)
                if conv_id:
                    is_new = False
                    self.log_message("Cache hit: continuing conversation %s", conv_id)
            
            # 1. Start action (new-conversation or send-message)
            if is_new:
                trimmed = trim_messages(messages)
                prompt = format_messages(trimmed)
                self.log_message("Starting new conversation with model %s, prompt length: %d", model_arg, len(prompt))
                cmd = [AGENTAPI_PATH, "new-conversation", model_arg, prompt]
                try:
                    result = subprocess.run(cmd, capture_output=True, text=True, check=True, env=env)
                    res_json = json.loads(result.stdout)
                    conv_id = res_json["response"]["newConversation"]["conversationId"]
                    self.log_message("Created conversation: %s", conv_id)
                except Exception as e:
                    stderr_output = getattr(e, "stderr", "") or ""
                    stdout_output = getattr(e, "stdout", "") or ""
                    self.log_message("Failed to create conversation: %s. stderr: %s, stdout: %s", str(e), stderr_output, stdout_output)
                    self.send_response(500)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "error": "Failed to invoke agentapi new-conversation",
                        "details": str(e),
                        "stdout": stdout_output,
                        "stderr": stderr_output
                    }).encode("utf-8"))
                    return
            else:
                prompt = messages[-1].get("content", "")
                self.log_message("Sending message to conversation %s, prompt length: %d", conv_id, len(prompt))
                cmd = [AGENTAPI_PATH, "send-message", conv_id, prompt]
                try:
                    result = subprocess.run(cmd, capture_output=True, text=True, check=True, env=env)
                    self.log_message("Sent message to conversation: %s", conv_id)
                except Exception as e:
                    stderr_output = getattr(e, "stderr", "") or ""
                    stdout_output = getattr(e, "stdout", "") or ""
                    self.log_message("Failed to send message: %s. stderr: %s, stdout: %s", str(e), stderr_output, stdout_output)
                    self.send_response(500)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "error": "Failed to invoke agentapi send-message",
                        "details": str(e),
                        "stdout": stdout_output,
                        "stderr": stderr_output
                    }).encode("utf-8"))
                    return

            # 2. Get initial lines of the transcript to only poll new lines
            transcript_path = os.path.join(BRAIN_DIR, conv_id, ".system_generated", "logs", "transcript.jsonl")
            initial_lines = 0
            # For continuing conversations, snapshot the current line count so we
            # only inspect lines written AFTER our send-message call.
            # For new conversations, the file doesn't exist yet — start at 0.
            if not is_new and os.path.exists(transcript_path):
                try:
                    with open(transcript_path, "r", encoding="utf-8") as f:
                        initial_lines = len(f.readlines())
                except Exception:
                    pass

            # 3. Poll the transcript log file for completion of the step
            timeout = 600  # 600 seconds — allow model loops to finish executing tools
            start_time = time.time()
            model_response = None
            error_response = None
            
            # Keywords that indicate a billing/quota hard stop in Antigravity
            QUOTA_KEYWORDS = [
                "quota reached", "individual quota", "out of credits",
                "billing", "payment required", "overages", "rate limit",
                "credits exhausted", "account suspended",
            ]

            while time.time() - start_time < timeout:
                if os.path.exists(transcript_path):
                    try:
                        with open(transcript_path, "r", encoding="utf-8") as f:
                            lines = f.readlines()
                        
                        new_lines = lines[initial_lines:]
                        
                        # Inspect lines in reverse order to find the latest completed assistant output
                        for line in reversed(new_lines):
                            if not line.strip():
                                continue
                            data = json.loads(line.strip())

                            # Early exit: detect billing/quota errors in transcript
                            # We only inspect actual error/system messages to avoid false positives on normal file reads containing keywords
                            is_error_step = (
                                data.get("type") == "ERROR_MESSAGE" or
                                data.get("status") == "ERROR" or
                                "error" in data
                            )
                            if is_error_step:
                                error_text = str(data.get("error") or data.get("content") or "").lower()
                                if any(kw in error_text for kw in QUOTA_KEYWORDS):
                                    raw = data.get("error") or data.get("content") or ""
                                    self.log_message("Detected error/quota in transcript: %s", raw[:120])
                                    error_response = (
                                        "⚠️ Antigravity reported an error:\n\n"
                                        f"> {raw}\n\n"
                                        "**This is likely a billing/quota issue.** Check your credits at antigravity.ai, "
                                        "then switch back with `/model`. Use `/model` to select a different model in the meantime."
                                    )
                                    break
                            
                            # Matches a completed MODEL turn containing actual text
                            if data.get("source") == "MODEL" and data.get("type") in ["PLANNER_RESPONSE", "GENERIC"]:
                                if data.get("status") != "DONE":
                                    continue
                                content = data.get("content")
                                if content is not None:
                                    # If it has thinking tool calls but no response content yet, it is still generating
                                    if not content.strip() and data.get("tool_calls"):
                                        continue
                                    model_response = content
                                    break
                        
                        if model_response is not None or error_response is not None:
                            break
                    except Exception as e:
                        self.log_message("Error parsing transcript: %s", str(e))
                time.sleep(0.5)

            if error_response is not None:
                self.log_message("Returning early error response to Hermes")
                send_text_response(error_response, msg_id="chatcmpl-error")
                return

            if model_response is None:
                self.log_message("Timeout waiting for model response")
                timeout_msg = (
                    "⚠️ Antigravity did not respond within 600 seconds.\n\n"
                    "**Possible causes:**\n"
                    "- You may be out of Antigravity credits (check antigravity.ai)\n"
                    "- The Antigravity desktop app may not be open\n"
                    "- The agentapi language server may have restarted\n\n"
                    "Switch to another model with `/model` while waiting for credits to restore."
                )
                send_text_response(timeout_msg, msg_id="chatcmpl-timeout")
                return

            # Save the new state in cache
            full_history = messages + [{"role": "assistant", "content": model_response}]
            h_full = get_messages_hash(full_history)
            cache[h_full] = conv_id
            save_cache(cache)

            # 4. Respond to client — send_text_response handles both streaming and non-streaming
            if stream_requested:
                self.log_message("Streaming response back to client")
                send_text_response(model_response, msg_id=f"chatcmpl-{conv_id}")
            else:
                self.log_message("Returning non-streaming response")
                send_text_response(model_response, msg_id=f"chatcmpl-{conv_id}")

            return

        self.send_response(404)
        self.end_headers()

def run(server_class=http.server.HTTPServer, handler_class=AntigravityBridgeHandler):
    server_address = ('', PORT)
    httpd = server_class(server_address, handler_class)
    try:
        sys.stderr.write(f"Starting Antigravity Bridge Proxy on port {PORT}...\n")
        sys.stderr.flush()
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    httpd.server_close()

if __name__ == '__main__':
    run()
