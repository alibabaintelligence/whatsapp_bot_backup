import json
import re

def generate_slug(name):
    """Generates a simple slug from a string."""
    s = name.lower()
    s = re.sub(r'[^\w\s-]', '', s)
    s = re.sub(r'[\s_-]+', '_', s)
    s = s.strip('_')
    return s

def transform_menu(source_data):
    """
    Transforms the menu from the source format to the target format.
    """
    source_menu = source_data['menu_data']
    
    # --- 1. Initialize the basic structure ---
    target_menu = {
        "restaurant_id": generate_slug(source_menu['restaurant_name']),
        "restaurant_name": source_menu['restaurant_name']
    }

    # --- 2. Process Combos and Extract Modifiers ---
    transformed_combos = []
    all_modifiers = {} 
    
    component_type_map = {
        "Empanadas": "empanada",
        "Refresco": "soda",
        "Aderezos": "aderezos"
    }

    source_combos = source_menu.get('combos', [{}])[0].get('items', [])

    for combo in source_combos:
        available_modifiers = [mod['id'] for mod in combo.get('modifiers', [])]
        
        for modifier in combo.get('modifiers', []):
            if modifier['id'] not in all_modifiers:
                all_modifiers[modifier['id']] = {
                    "name": modifier['name'],
                    "id": modifier['id'],
                    "options": [
                        {"id": opt['id'], "name": opt['name']} 
                        for opt in modifier.get('items', [])
                    ]
                }

        required_components = []
        for sub_item in combo.get('sub_items', []):
            item_name = sub_item.get('name')
            if item_name in component_type_map:
                required_components.append({
                    "type": component_type_map[item_name],
                    "quantity": sub_item.get('min_select', 0)
                })
        for modifier in combo.get('modifiers', []):
            if modifier.get('required', False):
                mod_name = modifier.get('name')
                if mod_name in component_type_map:
                     required_components.append({
                        "type": component_type_map[mod_name],
                        "quantity": modifier.get('min_select', 0)
                    })

        transformed_combos.append({
            "id": combo['id'],
            "name": combo['name'],
            "price": int(combo['price']),
            "description": combo.get('description', ''),
            "available_modifiers": available_modifiers,
            "required_components": required_components
        })

    target_menu['combos'] = transformed_combos

    # --- 3. Process Categories ---
    transformed_categories = []
    
    combos_category = {
        "name": "Combos",
        "id": "combos",
        "comment": "Categoria temporal para facilitar validacion, NO son diferentes a los combos listados en la seccion de combos arriba, NO duplicar combos, comparten ID",
        "items": [
            {"id": c['id'], "name": c['name'], "price": c['price']}
            for c in transformed_combos
        ]
    }
    transformed_categories.append(combos_category)

    for category in source_menu.get('categories', []):
        new_category = {
            "name": category['name'],
            "id": category['id'],
            "items": []
        }
        
        category_items = []
        for item in category.get('items', []):
            new_item = {
                "id": item['id'],
                "name": item['name'],
                "price": int(item['price'])
            }
            if 'description' in item and item['description']:
                new_item['description'] = item['description']
            
            if item['id'] == 'empanada_quesolovers':
                new_item['comment'] = "Elegir al pedir empanada de queso"
            
            category_items.append(new_item)
        
        new_category['items'] = category_items
        transformed_categories.append(new_category)

    target_menu['categories'] = transformed_categories

    # --- 4. Finalize Modifiers List ---
    final_modifiers = list(all_modifiers.values())
    for mod in final_modifiers:
        if mod['id'] == 'soda':
            mod['comment'] = "No tiene precio unitario, solo se puede pedir en combos"
            
    target_menu['modifiers'] = final_modifiers

    return target_menu
