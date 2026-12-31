import { Component, type ReactNode } from 'react'
import { btn, Empty } from '../lib/ui'
import { navigate } from '../lib/nav'

// A render error in one page must not blank everything: used around each console page and around the whole app. Keyed by path, so moving to another page resets it.
export class PageGuard extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  componentDidCatch(error: unknown) { console.error('page crashed', error) } // no user data: the error object only
  render() {
    if (!this.state.failed) return this.props.children
    return (
      <Empty icon="x" title="이 화면을 여는 중에 문제가 생겼어요" body="다른 화면은 그대로 쓸 수 있어요. 다시 시도해도 같으면 새로고침해 주세요."
        action={<><button className={btn()} onClick={() => this.setState({ failed: false })}>다시 시도</button>
          <button className={btn('grey')} onClick={() => { this.setState({ failed: false }); navigate('/app') }}>홈으로</button></>} />
    )
  }
}
