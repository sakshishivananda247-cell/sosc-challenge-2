# 1. Which AI tool and model did you use?
I have used:
 AI tool: OpenCode,
 AI model: DeepSeek V4.1 Flash 1214,
 
 Hugging Face link:  https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214


# 2. Which prompt helped you most, and why?
In my Express repository test, the analyzer detected dependencies and installation instructions but did not display testing instructions.
Please inspect Express's package.json and improve the analyzer to:
1. Detect the test script.
2. Display the correct test command (`npm test`) if configured.
3. Identify Mocha as the testing framework.
4. Explain that Express is a Node.js framework/library.
5. Never invent commands.
Preserve all existing features and design. Test the changes without executing repository commands.

This above prompt helped because it instructed the AI to identify the correct testing commands from a GitHub repository, making the setup process easier for beginners.


# 3. When was AI wrong? How did you find out and what did you do?
Initially, my tool was not showing the testing command for the Express repository.
I tested it and found that the npm test command was missing. I asked OpenCode to fix the issue.


# 4. Which important decision did you make yourself, and why?
I decided to make this project a website instead of only a command-line tool, because I wanted beginners to use it easily through a browser.


