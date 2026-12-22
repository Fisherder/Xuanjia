import type { Metadata } from 'next';
import localFont from 'next/font/local';
import { GeistSans } from 'geist/font/sans';
import { GeistMono } from 'geist/font/mono';
import './globals.css';
import '@openmaic/renderer/fonts.css';
import 'katex/dist/katex.min.css';
import { ThemeProvider } from '@/lib/hooks/use-theme';
import { I18nProvider } from '@/lib/hooks/use-i18n';
import { Toaster } from '@/components/ui/sonner';
import { IntegratedThemeBridge } from '@/components/integrated-theme-bridge';

export const dynamic = 'force-dynamic';

const inter = localFont({
  src: '../node_modules/@fontsource-variable/inter/files/inter-latin-wght-normal.woff2',
  variable: '--font-sans',
  weight: '100 900',
});

export const metadata: Metadata = {
  title: '玄甲全局智能体',
  description: '玄甲全局智能体的教学内容、互动课堂与实训渲染能力。',
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  const integrated = /^(1|true|yes)$/i.test(process.env.AISECEDU_INTEGRATED?.trim() || '');
  return (
    <html lang={integrated ? 'zh-CN' : 'en'} className={inter.variable} suppressHydrationWarning>
      <head>
        {integrated && process.env.NEXT_PUBLIC_BASE_PATH ? (
          <script
            // The vendored renderer uses root-relative browser API calls. Add
            // the isolated base path before hydration so those calls stay scoped.
            dangerouslySetInnerHTML={{
              __html: `(function(){var b=${JSON.stringify(process.env.NEXT_PUBLIC_BASE_PATH)};var f=window.fetch.bind(window);window.fetch=function(i,n){if(typeof i==='string'&&i.indexOf('/api/')===0)i=b+i;else if(i instanceof Request){var u=new URL(i.url);if(u.origin===location.origin&&u.pathname.indexOf('/api/')===0){u.pathname=b+u.pathname;i=new Request(u.toString(),i)}}return f(i,n)}})();`,
            }}
          />
        ) : null}
      </head>
      <body
        data-aisecedu-integrated={integrated ? 'true' : 'false'}
        className={`${GeistSans.variable} ${GeistMono.variable} antialiased`}
        suppressHydrationWarning
      >
        <ThemeProvider>
          <IntegratedThemeBridge />
          <I18nProvider>
            {children}
            <Toaster position="top-center" />
          </I18nProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
