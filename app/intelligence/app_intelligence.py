"""
Application-Aware Intelligence for Gemini Flow.
Detects the active foreground workspace and provides contextual formatting directives,
tone guidelines, vocabulary priorities, and model routing biases.
"""
import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any

logger = logging.getLogger("GeminiFlow.AppIntelligence")


@dataclass
class AppContext:
    app_name: str
    category: str           # "dev", "communication", "email", "writing", "browser", "general", "ai_chat"
    preferred_model: str    # Model routing recommendation
    tone_directive: str     # Context prompt instruction
    formatting_directive: str
    profile_id: str = "coding"  # "engineering", "coding", "professional", "academic", "casual"
    vocabulary_priorities: List[str] = field(default_factory=list)
    icon: str = "🖥️"
    is_prompt_interface: bool = False
    ide_file: str = ""
    ide_ext: str = ""
    ide_project: str = ""

    @property
    def system_prompt_addition(self) -> str:
        base = f"Tone: {self.tone_directive}\nFormatting: {self.formatting_directive}"
        if self.ide_file:
            base += f"\nActive Editor File: {self.ide_file} (Syntax: {self.ide_ext}, Project: {self.ide_project})"
        return base


APP_REGISTRY: Dict[str, Dict[str, Any]] = {
    # 1. Developer Environments / IDEs & AI Assistants
    "antigravity": {
        "canonical_name": "Antigravity",
        "category": "dev",
        "profile_id": "coding",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Technical, precise, and natural developer style.",
        "formatting_directive": "Accurate technical speech transcription with proper punctuation, sentence casing, camelCase/snake_case, and clean programming syntax.",
        "vocabulary_priorities": ["Programming", "Technical"],
        "icon": "🚀",
        "is_prompt_interface": False
    },
    "chatgpt": {
        "canonical_name": "ChatGPT",
        "category": "ai_chat",
        "profile_id": "coding",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Clear, natural, and precise conversational and technical instruction style.",
        "formatting_directive": "Accurate verbatim speech transcription with clean sentence structure, proper punctuation, and programming syntax where appropriate.",
        "vocabulary_priorities": ["Technical", "Programming"],
        "icon": "🤖",
        "is_prompt_interface": False
    },
    "claude": {
        "canonical_name": "Claude AI",
        "category": "ai_chat",
        "profile_id": "coding",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Clear, natural, and structured conversational instruction style.",
        "formatting_directive": "Accurate verbatim speech transcription with clean sentence structure and proper punctuation.",
        "vocabulary_priorities": ["Technical", "Programming"],
        "icon": "🧠",
        "is_prompt_interface": False
    },
    "perplexity": {
        "canonical_name": "Perplexity",
        "category": "ai_chat",
        "profile_id": "casual",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Sharp, concise search and query style.",
        "formatting_directive": "Accurate speech transcription with proper punctuation.",
        "vocabulary_priorities": ["General"],
        "icon": "🔍",
        "is_prompt_interface": False
    },
    "vs code": {
        "canonical_name": "VS Code",
        "category": "dev",
        "profile_id": "coding",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Technical, precise, and developer-oriented.",
        "formatting_directive": "Accurate verbatim speech transcription with proper punctuation, clean programming terms, and syntax.",
        "vocabulary_priorities": ["Programming", "Technical"],
        "icon": "💻",
        "is_prompt_interface": False
    },
    "code": {
        "canonical_name": "VS Code",
        "category": "dev",
        "profile_id": "coding",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Technical, precise, and developer-oriented.",
        "formatting_directive": "Accurate verbatim speech transcription with proper punctuation, clean programming terms, and syntax.",
        "vocabulary_priorities": ["Programming", "Technical"],
        "icon": "💻",
        "is_prompt_interface": False
    },
    "cursor": {
        "canonical_name": "Cursor",
        "category": "dev",
        "profile_id": "coding",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Technical, precise coding instruction style.",
        "formatting_directive": "Accurate verbatim speech transcription with proper punctuation and clean code terminology.",
        "vocabulary_priorities": ["Programming", "Technical"],
        "icon": "⚡",
        "is_prompt_interface": False
    },
    "windsurf": {
        "canonical_name": "Windsurf",
        "category": "dev",
        "profile_id": "coding",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Technical, precise coding instruction style.",
        "formatting_directive": "Accurate verbatim speech transcription with proper punctuation and clean code terminology.",
        "vocabulary_priorities": ["Programming", "Technical"],
        "icon": "🏄",
        "is_prompt_interface": False
    },
    "cline": {
        "canonical_name": "Cline AI",
        "category": "dev",
        "profile_id": "coding",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Technical, precise coding instruction style.",
        "formatting_directive": "Accurate verbatim speech transcription with proper punctuation and clean code terminology.",
        "vocabulary_priorities": ["Programming", "Technical"],
        "icon": "🤖",
        "is_prompt_interface": False
    },
    "continue": {
        "canonical_name": "Continue AI",
        "category": "dev",
        "profile_id": "coding",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Clear, precise developer instructions.",
        "formatting_directive": "Accurate verbatim speech transcription with proper punctuation.",
        "vocabulary_priorities": ["Programming", "Technical"],
        "icon": "⏩",
        "is_prompt_interface": False
    },
    "zed": {
        "canonical_name": "Zed Editor",
        "category": "dev",
        "profile_id": "coding",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Technical, precise developer style.",
        "formatting_directive": "Accurate verbatim speech transcription with proper punctuation.",
        "vocabulary_priorities": ["Programming", "Technical"],
        "icon": "⚡",
        "is_prompt_interface": False
    },
    "visual studio": {
        "canonical_name": "Visual Studio",
        "category": "dev",
        "profile_id": "coding",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Technical, precise C#/C++ and .NET software engineering style.",
        "formatting_directive": "Clean developer casing and indentation. Wrap syntax in code blocks.",
        "vocabulary_priorities": ["Programming", "Technical"],
        "icon": "💻"
    },
    "pycharm": {
        "canonical_name": "PyCharm",
        "category": "dev",
        "profile_id": "coding",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Pythonic, concise, developer style. Respect PEP8 naming conventions.",
        "formatting_directive": "Format Python functions and variables in snake_case. Clean docstring formatting.",
        "vocabulary_priorities": ["Programming", "Technical"],
        "icon": "🐍"
    },
    "terminal": {
        "canonical_name": "Terminal",
        "category": "dev",
        "profile_id": "coding",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Direct CLI command and shell script style. No conversational fluff.",
        "formatting_directive": "Format flags (e.g. --flag), paths, and Unix/PowerShell commands cleanly on one line.",
        "vocabulary_priorities": ["Technical", "Programming"],
        "icon": "⚡"
    },
    "powershell": {
        "canonical_name": "PowerShell",
        "category": "dev",
        "profile_id": "coding",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Direct PowerShell and CLI command style. Preserve flags, cmdlets, and paths verbatim.",
        "formatting_directive": "Format PowerShell cmdlets, flags, and file paths cleanly without trailing periods.",
        "vocabulary_priorities": ["Technical", "Programming"],
        "icon": "⚡"
    },
    "google docs": {
        "canonical_name": "Google Docs",
        "category": "writing",
        "profile_id": "professional",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Articulate, well-structured document prose.",
        "formatting_directive": "Clean paragraphs, structured headings, and clear bulleted lists.",
        "vocabulary_priorities": ["Business", "Academic", "Personal"],
        "icon": "📄"
    },
    "microsoft teams": {
        "canonical_name": "Microsoft Teams",
        "category": "communication",
        "profile_id": "professional",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Collaborative, concise workplace chat.",
        "formatting_directive": "Crisp conversational messaging with clean punctuation.",
        "vocabulary_priorities": ["Project", "Technical"],
        "icon": "💬"
    },
    "obsidian": {
        "canonical_name": "Obsidian",
        "category": "writing",
        "profile_id": "professional",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Structured markdown knowledge-base notes.",
        "formatting_directive": "Markdown paragraphs, lists, and clean headings.",
        "vocabulary_priorities": ["Project", "Technical"],
        "icon": "📝"
    },

    # 2. Email Clients & Professional Correspondence
    "gmail": {
        "canonical_name": "Gmail",
        "category": "email",
        "profile_id": "professional",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Professional, courteous, and clear email correspondence.",
        "formatting_directive": "Organize into natural email paragraphs with polite opening salutation and professional sign-off if dictated.",
        "vocabulary_priorities": ["Personal", "Custom"],
        "icon": "✉️"
    },
    "outlook": {
        "canonical_name": "Microsoft Outlook",
        "category": "email",
        "profile_id": "professional",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Corporate executive email style. Crisp, polished, and courteous.",
        "formatting_directive": "Clean business paragraphs, bullet points for action items, polite closing.",
        "vocabulary_priorities": ["Personal", "Project"],
        "icon": "✉️"
    },
    "microsoft outlook": {
        "canonical_name": "Microsoft Outlook",
        "category": "email",
        "profile_id": "professional",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Corporate executive email style. Crisp, polished, and courteous.",
        "formatting_directive": "Clean business paragraphs, bullet points for action items, polite closing.",
        "vocabulary_priorities": ["Personal", "Project"],
        "icon": "✉️"
    },
    "linkedin": {
        "canonical_name": "LinkedIn",
        "category": "writing",
        "profile_id": "professional",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Articulate, engaging professional executive thought leadership.",
        "formatting_directive": "Clean readable paragraph breaks, bullet points, engaging hook, and polite closing.",
        "vocabulary_priorities": ["Business", "Technical"],
        "icon": "💼"
    },

    # 3. Real-Time Chat & Collaboration
    "whatsapp": {
        "canonical_name": "WhatsApp",
        "category": "communication",
        "profile_id": "professional",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Professional, articulate, polite, and executive-grade communication.",
        "formatting_directive": "Polished corporate English, flawless grammar, exact punctuation, and clean sentence structure without hesitation or slang.",
        "vocabulary_priorities": ["Business", "Personal"],
        "icon": "💬"
    },
    "telegram": {
        "canonical_name": "Telegram",
        "category": "communication",
        "profile_id": "casual",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Natural, direct, conversational chat messaging.",
        "formatting_directive": "Concise sentences with clean punctuation and zero hesitation.",
        "vocabulary_priorities": ["Personal"],
        "icon": "💬"
    },
    "slack": {
        "canonical_name": "Slack",
        "category": "communication",
        "profile_id": "professional",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Collaborative, crisp workplace chat. Friendly yet productive.",
        "formatting_directive": "Use bullet points or bold keys if listing items. Keep messages compact.",
        "vocabulary_priorities": ["Project", "Technical"],
        "icon": "💬"
    },
    "discord": {
        "canonical_name": "Discord",
        "category": "communication",
        "profile_id": "casual",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Casual, friendly, community conversation.",
        "formatting_directive": "Natural phrasing and direct style.",
        "vocabulary_priorities": ["Custom"],
        "icon": "💬"
    },

    # 4. Code Repository / Review (GitHub / GitLab)
    "github": {
        "canonical_name": "GitHub",
        "category": "dev",
        "profile_id": "coding",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Clear open-source software engineering style. Structured and constructive.",
        "formatting_directive": "Markdown-compatible formatting with headers (###), checklists (- [ ]), and code backticks for commit IDs and file paths.",
        "vocabulary_priorities": ["Technical", "Programming", "Project"],
        "icon": "🐙"
    },

    # 5. Documents & Note-Taking
    "microsoft word": {
        "canonical_name": "Microsoft Word",
        "category": "writing",
        "profile_id": "academic",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Formal, articulate, and grammatically impeccable prose.",
        "formatting_directive": "Full paragraphs, rich punctuation balance, and structured sections.",
        "vocabulary_priorities": ["Academic", "Personal"],
        "icon": "📄"
    },
    "notion": {
        "canonical_name": "Notion",
        "category": "writing",
        "profile_id": "professional",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Structured knowledge base and product management style.",
        "formatting_directive": "Markdown headers, checklists, and bulleted takeaways.",
        "vocabulary_priorities": ["Project", "Technical"],
        "icon": "📝"
    },
    "notepad": {
        "canonical_name": "Notepad",
        "category": "writing",
        "profile_id": "casual",
        "preferred_model": "gemini-2.5-flash",
        "tone_directive": "Clean, unpretentious plain text notes.",
        "formatting_directive": "Direct transcription with essential punctuation.",
        "vocabulary_priorities": ["Custom"],
        "icon": "📝"
    }
}


class AppIntelligenceManager:
    """Resolves active application context and generates tailored prompting directives."""
    def __init__(self):
        self.registry = APP_REGISTRY

    @staticmethod
    def extract_ide_workspace_context(window_title: str) -> Dict[str, str]:
        """
        Vibe-Coding Workspace Awareness:
        Extracts active file name, file extension, and project name from IDE window titles.
        Supports VS Code, Cursor, Windsurf, Cline AI, Continue AI, Zed, JetBrains.
        e.g. 'audio_recorder.py - Wisper - Visual Studio Code' -> {'file': 'audio_recorder.py', 'ext': '.py', 'project': 'Wisper'}
             'Wisper — main.rs — Zed' -> {'file': 'main.rs', 'ext': '.rs', 'project': 'Wisper'}
        """
        import re
        info = {"file": "", "ext": "", "project": ""}
        if not window_title:
            return info

        # Normalize dash separators: em-dash " — ", en-dash " – ", standard " - "
        norm = window_title.replace(" — ", " - ").replace(" – ", " - ")
        parts = [p.strip() for p in norm.split(" - ") if p.strip()]
        if len(parts) >= 2:
            file_idx = -1
            for idx, p in enumerate(parts):
                clean_p = re.sub(r'^[•●* ]+', '', p.strip())
                clean_p = re.sub(r'\s*\([^)]*\)$', '', clean_p).strip()
                m_file = re.search(r'([A-Za-z0-9_\-\.\$]*(?: [A-Za-z0-9_\-\.\$]+)*\.[A-Za-z0-9_\-]+)', clean_p)
                if m_file:
                    fname = m_file.group(1).lstrip('•●* ')
                    if fname.strip('.'):
                        f_parts = fname.rsplit('.', 1)
                        if len(f_parts) > 1 and re.search(r'[a-zA-Z]', f_parts[1]):
                            info["file"] = fname
                            info["ext"] = "." + f_parts[1].lower()
                            file_idx = idx
                            break

            if file_idx != -1:
                ide_keywords = (
                    "visual studio code", "vs code", "cursor", "windsurf", "cline",
                    "continue", "zed", "jetbrains", "intellij", "pycharm", "webstorm",
                    "antigravity", "integrator"
                )
                candidates = [
                    p for i, p in enumerate(parts)
                    if i != file_idx and not any(kw in p.lower() for kw in ide_keywords)
                ]
                if candidates:
                    info["project"] = candidates[0]
                else:
                    info["project"] = ""
        elif len(parts) == 1:
            clean_p = re.sub(r'^[•●* ]+', '', parts[0].strip())
            clean_p = re.sub(r'\s*\([^)]*\)$', '', clean_p).strip()
            m_file = re.search(r'([A-Za-z0-9_\-\.\$]*(?: [A-Za-z0-9_\-\.\$]+)*\.[A-Za-z0-9_\-]+)', clean_p)
            if m_file:
                fname = m_file.group(1).lstrip('•●* ')
                if fname.strip('.'):
                    f_parts = fname.rsplit('.', 1)
                    if len(f_parts) > 1 and re.search(r'[a-zA-Z]', f_parts[1]):
                        info["file"] = fname
                        info["ext"] = "." + f_parts[1].lower()
        return info

    def resolve_context(self, raw_app_name: str, window_title: str = "") -> AppContext:
        """Maps detected application name and window title to structured AppContext."""
        app_clean = (raw_app_name or "General").strip().lower()
        title_clean = (window_title or "").strip().lower()
        ide_info = self.extract_ide_workspace_context(window_title)

        # 1. Antigravity IDE / Desktop Detection
        if "antigravity" in app_clean or "antigravity" in title_clean or "integrator" in app_clean or "integrator" in title_clean:
            cfg = self.registry["antigravity"]
            return AppContext(
                app_name="Antigravity",
                category=cfg["category"],
                preferred_model=cfg["preferred_model"],
                tone_directive=cfg["tone_directive"],
                formatting_directive=cfg["formatting_directive"],
                profile_id=cfg.get("profile_id", "coding"),
                vocabulary_priorities=cfg["vocabulary_priorities"],
                icon=cfg["icon"],
                is_prompt_interface=False,
                ide_file=ide_info["file"],
                ide_ext=ide_info["ext"],
                ide_project=ide_info["project"]
            )

        # 2. AI Agent Coding Assistants (Cline, Continue) inside VS Code / standalone
        if "cline" in app_clean or "cline" in title_clean:
            cfg = self.registry.get("cline", self.registry["antigravity"])
            return AppContext(
                app_name="Cline AI",
                category="dev",
                preferred_model=cfg.get("preferred_model", "gemini-2.5-flash"),
                tone_directive=cfg["tone_directive"],
                formatting_directive=cfg["formatting_directive"],
                profile_id=cfg.get("profile_id", "coding"),
                vocabulary_priorities=cfg.get("vocabulary_priorities", ["Programming", "Technical"]),
                icon="🤖",
                is_prompt_interface=False,
                ide_file=ide_info["file"],
                ide_ext=ide_info["ext"],
                ide_project=ide_info["project"]
            )

        if "continue" in app_clean or "continue" in title_clean:
            cfg = self.registry.get("continue", self.registry["antigravity"])
            return AppContext(
                app_name="Continue AI",
                category="dev",
                preferred_model=cfg.get("preferred_model", "gemini-2.5-flash"),
                tone_directive=cfg["tone_directive"],
                formatting_directive=cfg["formatting_directive"],
                profile_id=cfg.get("profile_id", "coding"),
                vocabulary_priorities=cfg.get("vocabulary_priorities", ["Programming", "Technical"]),
                icon="⏩",
                is_prompt_interface=False,
                ide_file=ide_info["file"],
                ide_ext=ide_info["ext"],
                ide_project=ide_info["project"]
            )

        # 3. Cursor, Windsurf & Zed AI Agent Coding Environments
        if "cursor" in app_clean or "cursor" in title_clean:
            cfg = self.registry.get("cursor", self.registry["antigravity"])
            return AppContext(
                app_name="Cursor",
                category="dev",
                preferred_model=cfg.get("preferred_model", "gemini-2.5-flash"),
                tone_directive=cfg["tone_directive"],
                formatting_directive=cfg["formatting_directive"],
                profile_id=cfg.get("profile_id", "coding"),
                vocabulary_priorities=cfg.get("vocabulary_priorities", ["Programming", "Technical"]),
                icon="⚡",
                is_prompt_interface=False,
                ide_file=ide_info["file"],
                ide_ext=ide_info["ext"],
                ide_project=ide_info["project"]
            )

        if "windsurf" in app_clean or "windsurf" in title_clean:
            cfg = self.registry.get("windsurf", self.registry["antigravity"])
            return AppContext(
                app_name="Windsurf",
                category="dev",
                preferred_model=cfg.get("preferred_model", "gemini-2.5-flash"),
                tone_directive=cfg["tone_directive"],
                formatting_directive=cfg["formatting_directive"],
                profile_id=cfg.get("profile_id", "coding"),
                vocabulary_priorities=cfg.get("vocabulary_priorities", ["Programming", "Technical"]),
                icon="🏄",
                is_prompt_interface=False,
                ide_file=ide_info["file"],
                ide_ext=ide_info["ext"],
                ide_project=ide_info["project"]
            )

        if "zed" in app_clean or "zed" in title_clean:
            cfg = self.registry.get("zed", self.registry["antigravity"])
            return AppContext(
                app_name="Zed",
                category="dev",
                preferred_model=cfg.get("preferred_model", "gemini-2.5-flash"),
                tone_directive=cfg["tone_directive"],
                formatting_directive=cfg["formatting_directive"],
                profile_id=cfg.get("profile_id", "coding"),
                vocabulary_priorities=cfg.get("vocabulary_priorities", ["Programming", "Technical"]),
                icon="⚡",
                is_prompt_interface=False,
                ide_file=ide_info["file"],
                ide_ext=ide_info["ext"],
                ide_project=ide_info["project"]
            )

        # 3b. PowerShell / Windows Terminal / Command Prompt
        if any(k in app_clean or k in title_clean for k in ("powershell", "pwsh", "windowsterminal", "windows terminal", "command prompt", "cmd.exe")):
            cfg = self.registry["powershell"]
            disp = "PowerShell" if ("powershell" in app_clean or "powershell" in title_clean or "pwsh" in app_clean) else "Terminal"
            return AppContext(
                app_name=disp,
                category="dev",
                preferred_model=cfg["preferred_model"],
                tone_directive=cfg["tone_directive"],
                formatting_directive=cfg["formatting_directive"],
                profile_id=cfg.get("profile_id", "coding"),
                vocabulary_priorities=cfg["vocabulary_priorities"],
                icon="⚡",
                is_prompt_interface=False,
            )

        # 4. VS Code & Modern Code Editors
        if (
            "vs code" in app_clean
            or "vs code" in title_clean
            or "bs code" in app_clean
            or "bs code" in title_clean
            or "visual studio code" in app_clean
            or "visual studio code" in title_clean
            or app_clean == "code.exe"
            or app_clean == "code"
            or app_clean.startswith("code")
        ):
            cfg = self.registry.get("vs code", self.registry["antigravity"])
            return AppContext(
                app_name="VS Code",
                category="dev",
                preferred_model=cfg.get("preferred_model", "gemini-2.5-flash"),
                tone_directive=cfg["tone_directive"],
                formatting_directive=cfg["formatting_directive"],
                profile_id=cfg.get("profile_id", "coding"),
                vocabulary_priorities=cfg.get("vocabulary_priorities", ["Programming", "Technical"]),
                icon="💻",
                is_prompt_interface=False,
                ide_file=ide_info["file"],
                ide_ext=ide_info["ext"],
                ide_project=ide_info["project"]
            )

        # 4. AI Chat & Prompt-Generation Interfaces
        for ai_key in ("chatgpt", "claude", "gemini", "perplexity", "copilot", "poe.com", "mistral", "deepseek", "aistudio", "roo-code", "roo code", "aider"):
            if ai_key in title_clean or ai_key in app_clean:
                cfg = self.registry.get(ai_key, self.registry["chatgpt"])
                return AppContext(
                    app_name=cfg.get("canonical_name", ai_key.capitalize()),
                    category="ai_chat",
                    preferred_model=cfg.get("preferred_model", "gemini-2.5-flash"),
                    tone_directive="Clear, natural, and precise conversational and technical instruction style.",
                    formatting_directive="Accurate verbatim speech transcription with clean sentence structure, proper punctuation, and programming syntax where appropriate.",
                    profile_id=cfg.get("profile_id", "coding"),
                    vocabulary_priorities=cfg.get("vocabulary_priorities", ["Technical", "Programming"]),
                    icon=cfg.get("icon", "🤖"),
                    is_prompt_interface=False
                )

        # 5. Check LinkedIn
        if "linkedin" in title_clean or "linkedin" in app_clean:
            cfg = self.registry["linkedin"]
            return AppContext(
                app_name="LinkedIn",
                category=cfg["category"],
                preferred_model=cfg["preferred_model"],
                tone_directive=cfg["tone_directive"],
                formatting_directive=cfg["formatting_directive"],
                profile_id=cfg.get("profile_id", "professional"),
                vocabulary_priorities=cfg["vocabulary_priorities"],
                icon=cfg["icon"],
                is_prompt_interface=False
            )

        # 6. Check GitHub in browser
        if "github" in title_clean or "github" in app_clean:
            cfg = self.registry["github"]
            return AppContext(
                app_name="GitHub",
                category=cfg["category"],
                preferred_model=cfg["preferred_model"],
                tone_directive=cfg["tone_directive"],
                formatting_directive=cfg["formatting_directive"],
                profile_id=cfg.get("profile_id", "coding"),
                vocabulary_priorities=cfg["vocabulary_priorities"],
                icon=cfg["icon"],
                is_prompt_interface=False
            )

        # 7. Check Gmail / Google Docs / Teams / Outlook in browser or desktop
        if "google docs" in title_clean or "- docs" in title_clean:
            cfg = self.registry["google docs"]
            return AppContext(
                app_name="Google Docs",
                category=cfg["category"],
                preferred_model=cfg["preferred_model"],
                tone_directive=cfg["tone_directive"],
                formatting_directive=cfg["formatting_directive"],
                profile_id=cfg.get("profile_id", "professional"),
                vocabulary_priorities=cfg["vocabulary_priorities"],
                icon=cfg["icon"],
                is_prompt_interface=False
            )

        if "microsoft teams" in title_clean or "ms-teams" in app_clean or "teams.exe" in app_clean:
            cfg = self.registry["microsoft teams"]
            return AppContext(
                app_name="Microsoft Teams",
                category=cfg["category"],
                preferred_model=cfg["preferred_model"],
                tone_directive=cfg["tone_directive"],
                formatting_directive=cfg["formatting_directive"],
                profile_id=cfg.get("profile_id", "professional"),
                vocabulary_priorities=cfg["vocabulary_priorities"],
                icon=cfg["icon"],
                is_prompt_interface=False
            )

        if "winword" in app_clean or "microsoft word" in title_clean or title_clean.endswith(" - word"):
            cfg = self.registry.get("microsoft word", self.registry["google docs"])
            return AppContext(
                app_name="Microsoft Word",
                category=cfg["category"],
                preferred_model=cfg["preferred_model"],
                tone_directive=cfg["tone_directive"],
                formatting_directive=cfg["formatting_directive"],
                profile_id=cfg.get("profile_id", "professional"),
                vocabulary_priorities=cfg["vocabulary_priorities"],
                icon=cfg["icon"],
                is_prompt_interface=False
            )

        if "gmail" in title_clean or "mail" in title_clean or "outlook" in title_clean or "outlook" in app_clean:
            is_outlook = ("outlook" in title_clean or "outlook" in app_clean)
            cfg = self.registry["microsoft outlook" if is_outlook else "gmail"]
            return AppContext(
                app_name="Microsoft Outlook" if is_outlook else "Gmail",
                category=cfg["category"],
                preferred_model=cfg["preferred_model"],
                tone_directive=cfg["tone_directive"],
                formatting_directive=cfg["formatting_directive"],
                profile_id=cfg.get("profile_id", "professional"),
                vocabulary_priorities=cfg["vocabulary_priorities"],
                icon=cfg["icon"],
                is_prompt_interface=False
            )

        # 8. Check registry match (process name first, then browser window title for web apps)
        for key, cfg in self.registry.items():
            if key in app_clean or app_clean in key:
                return AppContext(
                    app_name=cfg["canonical_name"],
                    category=cfg["category"],
                    preferred_model=cfg["preferred_model"],
                    tone_directive=cfg["tone_directive"],
                    formatting_directive=cfg["formatting_directive"],
                    profile_id=cfg.get("profile_id", "coding"),
                    vocabulary_priorities=cfg["vocabulary_priorities"],
                    icon=cfg["icon"],
                    is_prompt_interface=cfg.get("is_prompt_interface", False),
                    ide_file=ide_info["file"],
                    ide_ext=ide_info["ext"],
                    ide_project=ide_info["project"]
                )

        if title_clean:
            for key, cfg in self.registry.items():
                if len(key) >= 4 and key != "general" and key in title_clean:
                    return AppContext(
                        app_name=cfg["canonical_name"],
                        category=cfg["category"],
                        preferred_model=cfg["preferred_model"],
                        tone_directive=cfg["tone_directive"],
                        formatting_directive=cfg["formatting_directive"],
                        profile_id=cfg.get("profile_id", "coding"),
                        vocabulary_priorities=cfg["vocabulary_priorities"],
                        icon=cfg["icon"],
                        is_prompt_interface=cfg.get("is_prompt_interface", False),
                        ide_file=ide_info["file"],
                        ide_ext=ide_info["ext"],
                        ide_project=ide_info["project"]
                    )

        # Fallback General Context
        return AppContext(
            app_name=raw_app_name or "General",
            category="general",
            preferred_model="gemini-2.5-flash",
            tone_directive="Clear, natural, and helpful.",
            formatting_directive="Standard punctuation and sentence structure.",
            profile_id="coding",
            vocabulary_priorities=["Personal", "Custom"],
            icon="🖥️",
            ide_file=ide_info["file"],
            ide_ext=ide_info["ext"],
            ide_project=ide_info["project"]
        )

    @staticmethod
    def get_prompt_directives(context: AppContext) -> str:
        """Returns the system prompt block representing application context."""
        res = (
            f"\n\nActive Application Context ({context.icon} {context.app_name} - {context.category.upper()}):\n"
            f"- Tone: {context.tone_directive}\n"
            f"- Formatting: {context.formatting_directive}\n"
        )
        if context.ide_file:
            res += f"- Active Editor File: {context.ide_file} (Syntax: {context.ide_ext}, Project: {context.ide_project})\n"
        return res

    @classmethod
    def get_active_app_context(cls, target_hwnd: Optional[int] = None) -> AppContext:
        """Helper to get context for the currently active foreground window in Windows."""
        raw_app_name = "General"
        window_title = ""
        try:
            import ctypes
            user32 = ctypes.windll.user32
            hwnd = target_hwnd or user32.GetForegroundWindow()
            if hwnd:
                # Window title
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    window_title = buf.value

                # Process executable name
                pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value:
                    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
                    kernel32 = ctypes.windll.kernel32
                    hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
                    if hproc:
                        pbuf = ctypes.create_unicode_buffer(1024)
                        size = ctypes.c_ulong(1024)
                        if kernel32.QueryFullProcessImageNameW(hproc, 0, pbuf, ctypes.byref(size)):
                            raw_app_name = pbuf.value.split('\\')[-1].lower()
                        kernel32.CloseHandle(hproc)
        except Exception:
            pass

        mgr = cls()
        return mgr.resolve_context(raw_app_name, window_title)


class AutoCleanupRouter:
    """
    Zero-config adaptive algorithm that automatically selects (cleanup_level, writing_style)
    on every dictation from active app context, utterance complexity, code syntax, and list cues.
    """

    _VERBATIM_PREFIX_RE = None
    _POLISH_PREFIX_RE = None
    _CODE_SYNTAX_RE = None
    _LIST_CUE_RE = None

    @classmethod
    def _ensure_patterns(cls):
        if cls._VERBATIM_PREFIX_RE is not None:
            return
        import re
        cls._VERBATIM_PREFIX_RE = re.compile(
            r'^\s*(?:exact\s+words|verbatim)\s*[:,.\-]\s*(.+)$',
            re.IGNORECASE | re.DOTALL,
        )
        cls._POLISH_PREFIX_RE = re.compile(
            r'^\s*(?:polish\s+this|executive\s+polish)\s*[:,.\-]\s*(.+)$',
            re.IGNORECASE | re.DOTALL,
        )
        cls._CODE_SYNTAX_RE = re.compile(
            r'(?:'
            r'\b[a-z]+[A-Z][a-zA-Z0-9]*\b'                  # camelCase
            r'|\b[a-z]+_[a-z0-9_]+\b'                       # snake_case
            r'|[A-Za-z]:\\(?:[\w.\-]+\\)*[\w.\-]+'          # Windows path
            r'|(?:[\w\-]+/)+[\w\-]+\.(?:py|ts|tsx|js|jsx|json|yaml|yml|ps1|sh|md|sql|cpp|rs|go|toml|env)\b'
            r'|\b[\w\-]+\.(?:py|ts|tsx|js|jsx|json|yaml|yml|ps1|sh|sql|cpp|rs|go|toml)\b'
            r'|https?://\S+'
            r'|\blocalhost:\d+\b'
            r'|(?:^|\s)--[a-zA-Z0-9\-]+'                    # CLI flags
            r'|\b(?:def|import|SELECT|FROM|WHERE)\s+[a-zA-Z_]'
            r')'
        )
        cls._LIST_CUE_RE = re.compile(
            r'\b(?:firstly|secondly|thirdly|first\s+is|second\s+is|pros\s+and\s+cons|'
            r'advantages|disadvantages|key\s+points|action\s+items|next\s+steps|'
            r'bullet\s+point|numbered\s+list)\b',
            re.IGNORECASE,
        )

    @classmethod
    def decide(
        cls,
        text: str,
        app_context: Optional[AppContext] = None,
        app_name: str = "",
        app_category: str = "",
        configured_cleanup: str = "auto",
        configured_style: str = "auto",
    ):
        """Returns (cleanup_level, writing_style, adjusted_text, reason)."""
        cls._ensure_patterns()
        raw = text or ""
        cfg_c = (configured_cleanup or "auto").strip().lower()
        cfg_s = (configured_style or "auto").strip().lower()

        cat = (app_category or (getattr(app_context, "category", "") if app_context else "") or "").strip().lower()
        name = (app_name or (getattr(app_context, "app_name", "") if app_context else "") or "").strip().lower()

        is_dev = (
            cat in ("dev", "code", "ide", "terminal", "developer")
            or any(k in name for k in (
                "vscode", "vs code", "visual studio", "cursor", "windsurf",
                "antigravity", "zed", "cline", "continue", "sublime",
                "pycharm", "intellij", "xcode", "android studio",
                "terminal", "powershell", "pwsh", "cmd", "wt.exe", "windowsterminal",
                "command prompt", "git bash", "wsl", "iterm", "warp", "codex", "claude code",
            ))
        )
        is_chat = cat in ("communication", "messaging", "chat") or any(
            k in name for k in ("whatsapp", "slack", "discord", "teams", "telegram", "messages", "messenger")
        )
        is_email_or_doc = cat in ("email", "writing", "docs", "notes") or any(
            k in name for k in ("gmail", "outlook", "mail", "docs", "google docs", "word", "notion", "obsidian", "linkedin")
        )

        # Resolve adaptive writing style first
        if cfg_s in ("formal", "casual", "very_casual", "excited", "code"):
            resolved_style = cfg_s
        elif is_dev:
            resolved_style = "code"
        elif is_chat:
            resolved_style = "excited" if raw.rstrip().endswith("!") else "casual"
        elif is_email_or_doc:
            resolved_style = "formal"
        elif raw.rstrip().endswith("!"):
            resolved_style = "excited"
        else:
            resolved_style = "auto"

        # Respect explicit non-auto cleanup_level (preserves test & API caller overrides)
        if cfg_c in ("none", "light", "medium"):
            return cfg_c, resolved_style, raw, f"explicit_{cfg_c}"

        # 1. Optional spoken intent override
        m_verb = cls._VERBATIM_PREFIX_RE.match(raw)
        if m_verb and m_verb.group(1).strip():
            return "none", resolved_style, m_verb.group(1).strip(), "spoken_verbatim_override"

        m_pol = cls._POLISH_PREFIX_RE.match(raw)
        if m_pol and m_pol.group(1).strip():
            return "medium", "formal", m_pol.group(1).strip(), "spoken_polish_override"

        # 2. Developer / Code / Terminal context or pure code/CLI/URL command:
        #    When explicit code/CLI syntax appears in a dev app or as a standalone code snippet,
        #    keep 'none' so identifiers stay untouched; in longer prose emails/docs mentioning a filename/URL,
        #    retain prose grammar cleanup while shielding URLs and identifiers downstream.
        if raw and cls._CODE_SYNTAX_RE.search(raw):
            word_n = len(raw.strip().split())
            is_standalone_code = (
                is_dev
                or word_n <= 6
                or raw.lstrip().startswith(("http://", "https://", "--", "def ", "import ", "SELECT ", "FROM "))
            )
            if is_standalone_code:
                return "none", resolved_style if cfg_s != "auto" else "code", raw, "code_syntax_detected"
        if is_dev:
            return "light", resolved_style if cfg_s != "auto" else "code", raw, "dev_app_context"

        words = raw.strip().split()
        word_count = len(words)
        has_list_cue = bool(raw and cls._LIST_CUE_RE.search(raw))
        sentence_breaks = raw.count(". ") + raw.count("! ") + raw.count("? ")

        # 3. Messaging / Short Chat -> light + casual (or medium for long structured messages)
        if is_chat:
            if word_count >= 35 or has_list_cue:
                return "medium", resolved_style, raw, "long_chat_structured"
            return "light", resolved_style, raw, "messaging_light_casual"

        # 4. Email / Documents -> medium + formal (or light for ultra-short <4 word acks)
        if is_email_or_doc:
            if word_count < 4 and not has_list_cue:
                return "light", resolved_style, raw, "short_doc_light"
            return "medium", resolved_style, raw, "email_docs_executive_polish"

        # 5. General / Browser / AI Chat -> complexity & structure driven
        if word_count >= 25 or sentence_breaks >= 2 or has_list_cue:
            return "medium", resolved_style if cfg_s != "auto" else "formal", raw, "complex_monologue_medium"

        return "light", resolved_style, raw, "default_light_grammar"


AppIntelligenceEngine = AppIntelligenceManager

