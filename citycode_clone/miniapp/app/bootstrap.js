'use strict';
(() => {
  const demo = new URLSearchParams(location.search).has('demo');
  const version='v=2';
  if (demo) {
    const css=document.createElement('link');css.rel='stylesheet';css.href=`app.css?${version}`;document.head.appendChild(css);
  } else {
    const css=document.createElement('link');css.rel='stylesheet';css.href=`live.css?${version}`;document.head.appendChild(css);
  }
  const script=document.createElement('script');script.src=`${demo?'core.js':'live.js'}?${version}`;script.defer=true;document.body.appendChild(script);
})();
