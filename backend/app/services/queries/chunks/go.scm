(function_declaration name: (identifier) @name) @def.function
(method_declaration
  receiver: (parameter_list
    (parameter_declaration
      type: [(type_identifier) @recv (pointer_type (type_identifier) @recv)]))
  name: (field_identifier) @name) @def.method
(type_declaration (type_spec name: (type_identifier) @name type: (struct_type))) @def.class
(type_declaration (type_spec name: (type_identifier) @name type: (interface_type))) @def.interface
