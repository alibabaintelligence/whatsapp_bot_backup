
function GenerateResponse(input: TalkInput) -> string {
  client GEMINI_FLASH_2_5
  prompt #"

  {{input}}

  output_format #"
    {{ctx.output_format}}
  "#
}

