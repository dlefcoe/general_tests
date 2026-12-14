import os
from google import genai
from dotenv import load_dotenv


load_dotenv()

client = genai.Client(
    api_key = os.getenv("GEMINI_API_KEY"),
)

tools = [
    {
        'type': 'google_search',
    },
]

generation_config = {
    'max_output_tokens': 65536,
    'thinking_level': 'low',
}

# Available Gemini model options:
#
# Core Gemini 4 (Text, Code, Multimodal & Reasoning):
# - gemini-4-hydrogen        (fast general-purpose coding, agents, multimodal)
# - gemini-4-neon            (frontier intelligence for complex coding, research, analysis)
# - gemini-4-carbon          (deepest reasoning, complex engineering, science, security)
# - gemini-4-argon           (enterprise reasoning baseline)
#
# Lightweight & Earlier-Generation Text:
# - gemini-3.5-flash-lite    (lowest-cost, highest-throughput simple/high-volume tasks)
# - gemini-3.8-flash         (previous-gen flash)
# - gemini-3.6-flash         (previous-gen flash)
# - gemini-3.1-flash-lite    (previous-gen flash-lite)
# - gemini-3-flash           (previous-gen flash)
#
# Image Generation / Editing:
# - gemini-nano-banana-2.1   (default image model)
# - gemini-3-pro-image       (4K / studio image)
# - gemini-3.1-flash-image   (fast image)
# - gemini-3.1-flash-lite-image (lightweight image)
#
# Video & Live Audio/Video:
# - gemini-omni-1.2-flash
# - gemini-omni-1.1-flash
# - gemini-3.8-live
# - gemini-3.8-live-extended-thinking
#
# Audio (TTS / Transcription) & Specialized:
# - gemini-3.8-flash-tts
# - gemini-3.8-flash-lite-tts
# - gemini-3.5-transcribe
# - gemini-embedding-2
# - lyria-3.5
# - gemini-robotics-er-2-preview
interaction = client.interactions.create(
    model='models/gemini-4-hydrogen',
    input="""where does the sun rise?""",
    tools=tools,
    generation_config=generation_config,
    timeout=30,
)

print(interaction.steps[-1])


