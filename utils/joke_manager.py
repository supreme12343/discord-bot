import json
import os

DATA_FILE = "jokes_history.json"

def load_history():
    if not os.path.exists(DATA_FILE):
        return {}
    with open(DATA_FILE, "r") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            return {}

def save_history(history):
    with open(DATA_FILE, "w") as f:
        json.dump(history, f, indent=4)

def mark_as_told(user_id, joke_content):
    history = load_history()
    user_id = str(user_id)
    if user_id not in history:
        history[user_id] = []
    
    # Keep only last 50 jokes to avoid infinite growth
    history[user_id].append(joke_content)
    if len(history[user_id]) > 50:
        history[user_id].pop(0)
        
    save_history(history)

def is_already_told(user_id, joke_content):
    history = load_history()
    return joke_content in history.get(str(user_id), [])
