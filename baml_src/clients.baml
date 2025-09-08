
client<llm> GEMINI_FLASH_LITE_2_5 {
  provider "google-ai"
  options {
    model "gemini-2.5-flash-lite"
    api_key env.GEMINI_API_KEY
  }
}

client<llm> GEMINI_FLASH_2_5 {
  provider "google-ai"
  options {
    model "gemini-2.5-flash-preview-05-20"
    api_key env.GEMINI_API_KEY
  }
}

client<llm> GEMINI_PRO_2_5 {
  provider "google-ai"
  options {
    model "gemini-2.5-pro"
    api_key env.GEMINI_API_KEY
  }
}