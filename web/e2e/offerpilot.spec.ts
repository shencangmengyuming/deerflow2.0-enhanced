import { expect, test, type Page } from '@playwright/test';

const RESUME = [
  '候选人：集成验证工程师',
  '项目经历：负责面试系统后端迁移，使用 Python、FastAPI 与 SQLite。',
  '工作内容：实现幂等回答提交、重启恢复和安全日志，并编写端到端测试。',
  '成果：将关键接口回归测试覆盖到聊天、简历诊断和结构化面试流程。',
  '技能：Python、TypeScript、React、FastAPI、SQLite、Playwright。',
].join('\n');

const JD = [
  '岗位：后端工程师。',
  '要求：熟悉 Python、API 设计、数据库事务、自动化测试和故障恢复。',
  '能够解释技术取舍并用可验证的指标说明项目成果。',
].join('\n');

async function openView(page: Page, label: string) {
  await page.getByRole('button', { name: label, exact: true }).click();
}

async function pasteInterviewMaterial(page: Page, section: string, value: string) {
  const panel = page.locator('section').filter({ has: page.getByRole('heading', { name: section, exact: true }) });
  await panel.getByRole('button', { name: '粘贴', exact: true }).click();
  await panel.getByPlaceholder(`粘贴${section}正文`).fill(value);
}

test.describe.configure({ mode: 'serial' });

test('chat returns real model output instead of a simulated reply', async ({ page }) => {
  await page.goto('/');
  const input = page.getByPlaceholder('输入面试题或你的回答...');
  await input.fill('请用两句话说明数据库事务隔离级别的作用。');
  await input.press('Enter');

  const assistant = page.locator('.markdown-body').last();
  await expect(assistant).toContainText(/\S+/, { timeout: 120_000 });
  await expect(assistant).not.toContainText('模拟回复');
  await expect(assistant).not.toContainText(/^错误:/);
});

test('pasted resume produces semantic diagnosis and an explicit layout status', async ({ page }) => {
  await page.goto('/');
  await openView(page, '简历诊断');
  await page.getByRole('button', { name: '粘贴文本', exact: true }).click();
  await page.getByPlaceholder(/在此粘贴简历内容/).fill(RESUME);
  await page.getByRole('button', { name: '开始诊断', exact: true }).click();

  await expect(page.getByRole('heading', { name: '诊断完成', exact: true })).toBeVisible({ timeout: 120_000 });
  await expect(page.getByText(/共分析 \d+ 个语义章节/)).toBeVisible();
  await expect(page.getByText('视觉版式', { exact: true })).toBeVisible();
  await expect(page.getByText('未评估', { exact: true })).toBeVisible();
});

test('short interview restores after reload, speaks or falls back, and reaches a report', async ({ page }) => {
  test.setTimeout(12 * 60_000);
  await page.addInitScript(() => {
    class TestUtterance {
      lang = '';
      rate = 1;
      onstart: (() => void) | null = null;
      onend: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(readonly text: string) {}
    }
    Object.defineProperty(window, 'SpeechSynthesisUtterance', { configurable: true, value: TestUtterance });
    Object.defineProperty(window, 'speechSynthesis', {
      configurable: true,
      value: {
        cancel() {},
        speak(utterance: TestUtterance) {
          document.documentElement.dataset.offerpilotBrowserSpeech = 'started';
          utterance.onstart?.();
          utterance.onend?.();
        },
      },
    });
  });
  await page.goto('/');
  await openView(page, '模拟面试');
  await pasteInterviewMaterial(page, '职位描述（JD）', JD);
  await pasteInterviewMaterial(page, '候选人简历', RESUME);
  await page.getByRole('button', { name: '5', exact: true }).click();
  await page.getByRole('button', { name: '开始拷打', exact: true }).click();

  const answer = page.getByLabel('你的回答', { exact: true });
  await expect(answer).toBeVisible({ timeout: 120_000 });

  const speech = page.getByRole('button', { name: '朗读问题', exact: true });
  const ttsResponse = page.waitForResponse(
    (response) => response.url().includes('/api/tts'),
    { timeout: 30_000 },
  ).catch(() => null);
  await speech.click();
  const response = await ttsResponse;
  if (!response || response.status() !== 200) {
    await expect(page.locator('html')).toHaveAttribute('data-offerpilot-browser-speech', 'started');
  }
  await expect(answer).toBeEnabled();

  const questionBeforeReload = await page.locator('p.text-lg.font-semibold').innerText();
  await answer.fill('我会先定义一致性边界，再用事务和幂等键保证重复请求只提交一次，并通过故障注入验证恢复结果。');
  await page.reload();
  await expect(page.getByLabel('你的回答', { exact: true })).toBeVisible({ timeout: 120_000 });
  await expect(page.locator('p.text-lg.font-semibold')).toHaveText(questionBeforeReload.trim());

  for (let index = 0; index < 5; index += 1) {
    const currentAnswer = page.getByLabel('你的回答', { exact: true });
    if (await currentAnswer.isVisible().catch(() => false)) {
      await currentAnswer.fill(`第 ${index + 1} 轮回答：我会给出事实、个人职责、技术取舍、边界条件和可复现的验证指标。`);
      await page.getByRole('button', { name: '提交回答', exact: true }).click();
    }

    const reportButton = page.getByRole('button', { name: '生成面试报告', exact: true });
    if (await reportButton.isVisible({ timeout: 120_000 }).catch(() => false)) {
      await reportButton.click();
      break;
    }

    const nextButton = page.getByRole('button', { name: /继续深挖|校正基础理解|核对项目陈述|进入压力追问|进入下一覆盖点/ });
    await expect(nextButton).toBeVisible({ timeout: 120_000 });
    await nextButton.click();
  }

  await expect(page.getByRole('heading', { name: '面试报告', exact: true })).toBeVisible({ timeout: 120_000 });
});
