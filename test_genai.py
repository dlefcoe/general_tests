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
    'thinking_level': 'high',
}

interaction = client.interactions.create(
    model='models/gemini-4-hydrogen',
    input="""where does the sun rise?""",
    tools=tools,
    generation_config=generation_config,
)

print(interaction.steps[-1])


