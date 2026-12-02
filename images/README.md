# images: `draw`

One tool, `draw`: one picture from a prompt, made by a hosted image model.  The deployment's chat shows it under the tool call and saves it with the person's files.

## What it holds to

- **Through the gateway, never straight at the provider.**  The service calls the platform's gateway (`/v1/images/generations`) with a key of its own and the person's email as `user`, so every picture is a ledger row under the person who asked, priced, and inside the key's budget.
- **Generate only.**  The tool takes words and nothing else.  There is no edit tool and no picture comes in, because editing is where a real person's photo arrives, and with it likeness and deepfakes.
- **One picture a call**, at one of three shapes: `square` (1024×1024), `wide` (1360×768) and `tall` (768×1360).  These fit the MAI models' limits (each side at least 768, at most 1,056,768 pixels in all).  The model can't ask for ten, or for a bigger size that costs more.
- **A per-person ceiling an hour** (`ERRANDS_IMAGES_PER_HOUR`, 20 by default) across every chat on the box, held in memory, so a loop can't run up a bill in one turn.  A call that made no picture doesn't count.  The gateway's budget is the real limit.
- **The model's own content filter is the outer wall.**  MAI's filtering is built into the models, with no setting on the deployment to tighten.  The MAI Image 2.7 model card (November 2026) calls it defense in depth: filtered training data, then "prompt and output filtering to help detect and block harmful, abusive, or policy-violating content" around the deployed model.  It also says other models rewrite the prompt before the image model sees it ("prompt enhancement").  A blocked prompt comes back to the model as refused, with the instruction not to reword it to get past.  MAI's refusal is a 400 with the code `content_safety_violation` ("Input content violated mainline safety policies"; a photorealistic real person was refused, 2026-12-02), and `refused()` also knows LiteLLM's and Azure's words for the OpenAI image models.  At the gateway a refusal is a failure row under the person's email, at $0, holding the provider's error and none of the prompt.  The prompt sections in [`prompts/draw.txt`](../prompts/draw.txt) are the inner wall, and the weakest.
- **Shrunk before it's returned.**  The provider sends a ~2 MB PNG; the chat gets a JPEG no larger than `ERRANDS_IMAGES_RETURN_PX` (1024) on its long side, a few hundred KB.  That matters because the model is sent the picture on its next call too.
- **Nothing kept here.**  No prompt or picture is written to disk, and nothing logged names a person or a prompt.  The chat keeps the picture as the person's file; deleting the conversation doesn't delete it (the platform's design walls, "A tool that returns a picture").

## On the gateway

The image models are gateway routes like any other.  For Microsoft's MAI models on Foundry, in the box's LiteLLM config, with the resource's base URL (no path) and its key:

```yaml
  # Priced per token, from Azure's retail price list (Foundry Models, eastus,
  # Global, effective 2026-11-01): one 1024x1024 picture is 1,024 output tokens.
  # Flash: $1.75/M text in, $10/M image out (about 1.0 cent a picture).
  # 2.7:   $5/M text in,   $34/M image out (about 3.5 cents).
  # A Data Zone deployment is 10% more.  LiteLLM's own map has no 2.7 prices
  # yet, so without these the ledger says $0.  Not 2.5's rates ($19.50 and
  # $47 per M image out), which Foundry's pages also show.
  - model_name: MAI-Image-2.7-Flash
    litellm_params:
      model: azure_ai/MAI-Image-2.7-Flash
      api_base: os.environ/OFFICE_BASE_URL
      api_key: os.environ/OFFICE_API_KEY
      input_cost_per_token: 0.00000175
      output_cost_per_image_token: 0.00001
    model_info:
      mode: image_generation
      input_cost_per_token: 0.00000175
      output_cost_per_image_token: 0.00001
  - model_name: MAI-Image-2.7
    litellm_params:
      model: azure_ai/MAI-Image-2.7
      api_base: os.environ/OFFICE_BASE_URL
      api_key: os.environ/OFFICE_API_KEY
      input_cost_per_token: 0.000005
      output_cost_per_image_token: 0.000034
    model_info:
      mode: image_generation
      input_cost_per_token: 0.000005
      output_cost_per_image_token: 0.000034
```

`model:` after `azure_ai/` is the deployment's name on the Foundry resource.  Then mint the service's own key, good for those models only, with a budget, and put it in the box's `.env` as `ERRANDS_IMAGES_GATEWAY_KEY`:

```sh
curl -s http://127.0.0.1:4000/key/generate -H "Authorization: Bearer $LITELLM_MASTER_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"key_alias": "errands-images", "models": ["MAI-Image-2.7-Flash", "MAI-Image-2.7"],
       "max_budget": 25, "budget_duration": "30d"}'
```

After a picture, the spend row for `MAI-Image-2.7-Flash` should be about $0.0102, under the person's email.  A $0 row means the prices above didn't load.

## Mounting it

The network is `errands-images` and the URL `http://errands-images:8080/mcp`.  The chat must send `X-User-Email: "{{LIBRECHAT_USER_EMAIL}}"`: with no one asking, it draws nothing.  A mode that carries `draw` takes `prompts/draw.txt` in its prompt.  The testbench's `TESTBENCH_DRAW_MODES` is the worked example.

## Tests

`python -m pytest images/tests`, with the gateway stood in for.  No network.
