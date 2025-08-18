
client<llm> GEMINI_FLASH_LITE_2_5 {
  provider "google-ai"
  options {
    model "gemini-2.5-flash-lite"
  }
}

client<llm> GEMINI_FLASH_2_5 {
  provider "google-ai"
  options {
    model "gemini-2.5-flash"
  }
}

client<llm> GEMINI_PRO_2_5 {
  provider "google-ai"
  options {
    model "gemini-2.5-pro"
  }
}