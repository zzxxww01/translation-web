import { Suspense, lazy } from 'react';
import { createBrowserRouter, Navigate, RouterProvider, useParams } from 'react-router-dom';
import { useToolsStore } from './shared/stores/toolsStore';
import { AppLayout } from './components/layout/AppLayout';
import { AuthGate } from './components/layout/AuthGate';
import { NotFoundPage, RouteErrorPage } from './components/layout/NotFoundPage';

const Leaf = lazy(() => import('./features/leaf'));
const DocumentFeature = lazy(() =>
  import('./features/document/index.tsx').then(module => ({ default: module.DocumentFeature }))
);
const GlossaryFeature = lazy(() =>
  import('./features/glossary/index.tsx').then(module => ({ default: module.GlossaryFeature }))
);
const PostFeature = lazy(() =>
  import('./features/post/index.tsx').then(module => ({ default: module.PostFeature }))
);
const WechatFeature = lazy(() =>
  import('./features/wechat/index.tsx').then(module => ({ default: module.WechatFeature }))
);
const SlackFeature = lazy(() =>
  import('./features/slack/index.tsx').then(module => ({ default: module.SlackFeature }))
);
const ToolsFeature = lazy(() =>
  import('./features/tools/index.tsx').then(module => ({ default: module.ToolsFeature }))
);
const SkillsFeature = lazy(() =>
  import('./features/skills/index.tsx').then(module => ({ default: module.SkillsFeature }))
);
const ArticlesFeature = lazy(() =>
  import('./features/articles/index.tsx').then(module => ({ default: module.ArticlesFeature }))
);
// 78bcf2c 把确认工作台换成沉浸式模式时，连带删掉了质量报告页的路由，但侧栏的
// 「查看质量报告」按钮（DocumentSidebar）和 DocumentQualityPanel 的入口链接都还
// 指向这个路径——于是点了之后被静默重定向进沉浸式编辑器，整条质量报告链路
// （前端页面 + 后端 quality_report 服务）实际不可达。这里把它接回来。
const QualityReportPage = lazy(() =>
  import('./features/quality-report/index').then(module => ({
    default: module.QualityReportPage,
  }))
);

function ChatRedirect() {
  useToolsStore.getState().setCurrentTool('chat');
  return <Navigate to="/tools" replace />;
}

function RouteFallback() {
  return (
    <div className="flex min-h-[40vh] items-center justify-center">
      <div className="flex flex-col items-center gap-4">
        <div className="h-8 w-8 animate-spin rounded-full border-4 border-primary border-t-transparent" />
      </div>
    </div>
  );
}

function LazyPage({ children }: { children: React.ReactNode }) {
  return <Suspense fallback={<RouteFallback />}>{children}</Suspense>;
}

function LegacyDocumentWorkflowRedirect() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  return <Navigate to={`/document/${projectId}?mode=immersive`} replace />;
}

const router = createBrowserRouter([
  {
    path: '/',
    element: (
      <AuthGate>
        <AppLayout />
      </AuthGate>
    ),
    errorElement: <RouteErrorPage />,
    children: [
      {
        // 页面出错时只替换内容区，顶栏和导航还在，可以直接点去别处
        errorElement: <RouteErrorPage />,
        children: [
          { path: 'workbench', element: <LazyPage><Leaf /></LazyPage> },
          { path: 'media', element: <LazyPage><Leaf /></LazyPage> },
          {
            index: true,
            element: <Navigate to="/workbench" replace />,
          },
          {
            path: 'document/:projectId/confirmation',
            element: <LegacyDocumentWorkflowRedirect />,
          },
          {
            path: 'document/:projectId/quality-report',
            element: (
              <LazyPage>
                <QualityReportPage />
              </LazyPage>
            ),
          },
          {
            path: 'document/:projectId?/:sectionId?',
            element: (
              <LazyPage>
                <DocumentFeature />
              </LazyPage>
            ),
          },
          {
            path: 'articles/:projectId?',
            element: (
              <LazyPage>
                <ArticlesFeature />
              </LazyPage>
            ),
          },
          {
            // 文章库并进了「文章」
            path: 'substack',
            element: <Navigate to="/articles" replace />,
          },
          {
            path: 'post',
            element: (
              <LazyPage>
                <PostFeature />
              </LazyPage>
            ),
          },
          {
            path: 'wechat',
            element: (
              <LazyPage>
                <WechatFeature />
              </LazyPage>
            ),
          },
          {
            path: 'glossary',
            element: (
              <LazyPage>
                <GlossaryFeature />
              </LazyPage>
            ),
          },
          {
            path: 'slack',
            element: (
              <LazyPage>
                <SlackFeature />
              </LazyPage>
            ),
          },
          {
            path: 'tools',
            element: (
              <LazyPage>
                <ToolsFeature />
              </LazyPage>
            ),
          },
          {
            // 2026-11-28 Chatbot 收进工具箱（第二个工具）；旧链接 /chat 跳过去
            path: 'chat',
            element: <ChatRedirect />,
          },
          {
            path: 'skills',
            element: (
              <LazyPage>
                <SkillsFeature />
              </LazyPage>
            ),
          },
          // 远程终端页已由 Skill 页取代，旧书签直接跳过去
          {
            path: 'terminal',
            element: <Navigate to="/skills" replace />,
          },
          // Legacy route — redirect to new nested route
          {
            path: 'confirmation/:projectId',
            element: <LegacyDocumentWorkflowRedirect />,
          },
          {
            path: '*',
            element: <NotFoundPage />,
          },
        ],
      },
    ],
  },
]);

export function AppRouter() {
  return <RouterProvider router={router} />;
}
