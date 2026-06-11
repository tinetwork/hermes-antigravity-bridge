#!/usr/bin/env python3
import sys
import os
import shutil
import subprocess
import re
import argparse

SKILL_DIR = os.path.dirname(os.path.abspath(__file__))
PLIST_LABEL = "com.antigravity.bridge"
PLIST_FILENAME = f"{PLIST_LABEL}.plist"
HOME = os.path.expanduser("~")
LAUNCH_AGENTS_DIR = os.path.join(HOME, "Library", "LaunchAgents")
HERMES_CONFIG_PATH = os.path.join(HOME, ".hermes", "config.yaml")

def check_dependencies():
    agentapi_path = "/Users/martinramos/.gemini/antigravity/bin/agentapi"
    if not os.path.exists(agentapi_path):
        print(f"Error: agentapi not found at {agentapi_path}. Please install the Antigravity Desktop app first.")
        sys.exit(1)

def install(args):
    check_dependencies()
    print("Installing Antigravity Bridge Proxy...")
    
    bridge_dir = os.path.join(HOME, ".hermes", "bridge")
    os.makedirs(bridge_dir, exist_ok=True)
    dest_script = os.path.join(bridge_dir, "antigravity_bridge.py")
    dest_log = os.path.join(bridge_dir, "antigravity_bridge.log")
    dest_err = os.path.join(bridge_dir, "antigravity_bridge.err")
    dest_plist = os.path.join(LAUNCH_AGENTS_DIR, PLIST_FILENAME)
    
    # 1. Copy antigravity_bridge.py
    src_script = os.path.join(SKILL_DIR, "antigravity_bridge.py")
    print(f"Copying {src_script} -> {dest_script}")
    shutil.copy(src_script, dest_script)
    os.chmod(dest_script, 0o755)
    
    # 2. Customize PLIST
    src_plist = os.path.join(SKILL_DIR, PLIST_FILENAME)
    with open(src_plist, "r") as f:
        plist_content = f.read()
        
    python_path = sys.executable or "/opt/homebrew/bin/python3"
    plist_content = plist_content.replace("{PYTHON_PATH}", python_path)
    plist_content = plist_content.replace("{BRIDGE_SCRIPT_PATH}", dest_script)
    plist_content = plist_content.replace("{LOG_PATH}", dest_log)
    plist_content = plist_content.replace("{ERR_PATH}", dest_err)
    
    print(f"Writing customized plist to {dest_plist}")
    with open(dest_plist, "w") as f:
        f.write(plist_content)
        
    # 3. Load/Reload launchd agent
    print("Unloading old LaunchAgent (if exists)...")
    subprocess.run(["launchctl", "unload", dest_plist], capture_output=True)
    
    print("Loading LaunchAgent...")
    res = subprocess.run(["launchctl", "load", dest_plist], capture_output=True, text=True)
    if res.returncode != 0:
        print(f"Warning: launchctl load returned code {res.returncode}. stderr: {res.stderr}")
    else:
        print("LaunchAgent loaded successfully.")
        
    # 4. Update Hermes config.yaml — add the provider entry ONLY.
    # IMPORTANT: Never modify the model: default block. The user controls
    # which model is active via /model in the Hermes TUI. Changing the
    # default here would override their preference on every reinstall.
    if os.path.exists(HERMES_CONFIG_PATH):
        print("Configuring ~/.hermes/config.yaml...")
        with open(HERMES_CONFIG_PATH, "r") as f:
            config_content = f.read()
            
        # Add antigravity-custom under providers: if not already present.
        # Never touch the top-level model: block.
        if "antigravity-custom" not in config_content:
            if "providers: {}" in config_content:
                config_content = config_content.replace(
                    "providers: {}",
                    "providers:\n  antigravity-custom:\n    api: http://localhost:8089/v1\n    name: Antigravity Custom\n    default_model: antigravity-pro\n    models:\n      antigravity-pro: {}\n      antigravity-flash: {}"
                )
            else:
                config_content = re.sub(
                    r"(providers:\s*\n)",
                    r"\1  antigravity-custom:\n    api: http://localhost:8089/v1\n    name: Antigravity Custom\n    default_model: antigravity-pro\n    models:\n      antigravity-pro: {}\n      antigravity-flash: {}\n",
                    config_content
                )
            with open(HERMES_CONFIG_PATH, "w") as f:
                f.write(config_content)
            print("Success! ~/.hermes/config.yaml updated with antigravity-custom provider.")
            print("NOTE: Default model was NOT changed. Use /model in Hermes TUI to switch to Antigravity.")
        else:
            print("antigravity-custom provider is already configured in ~/.hermes/config.yaml.")
    else:
        print(f"Warning: ~/.hermes/config.yaml not found. Please configure custom provider targeting http://localhost:8089/v1 manually.")
        
    print("\nInstallation finished! Test the proxy using:")
    print("curl -N -X POST http://localhost:8089/v1/chat/completions -H \"Content-Type: application/json\" -d '{\"model\": \"antigravity-pro\", \"messages\": [{\"role\": \"user\", \"content\": \"hello\"}]}'")

def uninstall(args):
    print("Uninstalling Antigravity Bridge Proxy...")
    dest_plist = os.path.join(LAUNCH_AGENTS_DIR, PLIST_FILENAME)
    
    if os.path.exists(dest_plist):
        print("Unloading LaunchAgent...")
        subprocess.run(["launchctl", "unload", dest_plist], capture_output=True)
        try:
            os.remove(dest_plist)
            print(f"Deleted {dest_plist}")
        except Exception as e:
            print(f"Error deleting plist: {e}")
            
    dest_script = os.path.join(HOME, ".hermes", "bridge", "antigravity_bridge.py")
    if os.path.exists(dest_script):
        try:
            os.remove(dest_script)
            print(f"Deleted {dest_script}")
        except Exception as e:
            print(f"Error deleting script: {e}")
            
    print("Uninstall finished.")

def main():
    parser = argparse.ArgumentParser(description="Manage Antigravity Bridge Proxy for Hermes Agent")
    subparsers = parser.add_subparsers(dest="command", required=True)
    
    subparsers.add_parser("install", help="Install and start the bridge proxy daemon")
    subparsers.add_parser("uninstall", help="Stop and uninstall the bridge proxy daemon")
    
    args = parser.parse_args()
    if args.command == "install":
        install(args)
    elif args.command == "uninstall":
        uninstall(args)

if __name__ == "__main__":
    main()
