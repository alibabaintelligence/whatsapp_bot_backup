function MapOrderToIds(menu: Menu, order_text: string) -> ProposedOrder {
  client GEMINI_FLASH_2_5
  prompt #"
Convierte un pedido de restaurante en lenguaje natural a formato JSON estructurado.

MENÚ DISPONIBLE:
{{menu.raw_text}}

PEDIDO DEL CLIENTE:
{{order_text}}

TAREA: Convierte el pedido a JSON con IDs exactos del menú. NO calcules precios.

FORMATO REQUERIDO (solo JSON):
{{ctx.output_format}}
  "#
}

