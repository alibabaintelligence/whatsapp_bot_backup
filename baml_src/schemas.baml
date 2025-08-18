// Core type definitions shared across BAML functions

class ToolCall {
  name string @description("Tool name to invoke in Python. Example: add_item_to_order, add_modifier_to_item, remove_item_from_order, update_customer_info, process_location_coordinates, confirm_order, reset_order, provide_direct_response_instruction")
  args_json string? @description("JSON string with arguments for the tool. Suggested to include an 'instruction' field when using 'provide_direct_response_instruction'.")
}

class ActionPlan {
  actions ToolCall[] @description("Ordered list of tool calls to execute")
}

class ProposedOrderItem {
  item_id string
  quantity int
  modifiers string[]?
}

class ProposedOrder {
  items ProposedOrderItem[]
}

class TalkActionSummary {
  tool_name string
  tool_args_json string
  tool_result string
}

class TalkInput {
  instruction string?
  executed_actions TalkActionSummary[]
  conversation_log string @description("Serialized conversation log for additional context")
}

class Menu {
  raw_text string @description("Human-readable menu with exact IDs. Keep concise to reduce token usage.")
}

class ConversationState {
  order_type string?
  has_missing_required_fields bool?
}
